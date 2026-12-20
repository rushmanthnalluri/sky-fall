"""NVIDIA API catalog. Catalog reads are public and never include credentials."""

import io
import json
import re
import urllib.request

from .planner import NoRedirect, Planner

CATALOG = "https://integrate.api.nvidia.com/v1/models"
SUGGESTED = "nvidia/nemotron-3.5-super-vl-120b-a12b"
FAST = "nvidia/nemotron-3.5-lightning-30b-a3b"
VISION = "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning"
KIMI = "moonshotai/kimi-k3.1-pro"
ULTRA = "nvidia/nemotron-3-ultra-550b-a55b"
TEXT_ONLY = {ULTRA, FAST}
FEATURED = {
    SUGGESTED: "Nemotron 3.5 Super VL",
    FAST: "Nemotron 3.5 Lightning · Text only",
    VISION: "Nemotron 3 Nano Omni",
    KIMI: "Kimi K3.1 Pro · May time out",
    ULTRA: "Nemotron 3 Ultra · Text only",
    "qwen/qwen4-35b-a3b": "Qwen4 35B",
    "z-ai/glm-5.3-flash": "GLM 5.3 Flash",
}
_NON_CHAT = (
    "embed",
    "guard",
    "detector",
    "translate",
    "retriever",
    "safety",
    "gliner",
    "nvclip",
    "parse",
    "rerank",
    "reward",
    "topic",
    "decision",
    "calibration",
)


def models():
    with urllib.request.build_opener(NoRedirect).open(CATALOG, timeout=12) as response:
        raw = response.read(262145)
    if len(raw) > 262144:
        raise ValueError("Catalog too large")
    found = {
        m.get("id")
        for m in json.loads(raw)["data"]
        if isinstance(m, dict) and re.fullmatch(r"[a-zA-Z0-9._-]+/[a-zA-Z0-9._-]{1,120}", str(m.get("id")))
    }
    return [m for m in FEATURED if m in found] + sorted(
        m for m in found if m not in FEATURED and not any(word in m for word in _NON_CHAT)
    )[:100]


def probe(key, model, controls_only):
    from PIL import Image

    planner = Planner("NVIDIA", model, controls_only=controls_only)
    planner.session_key = key
    image = io.BytesIO()
    Image.new("RGB", (96, 96), "#ff8000").save(image, "JPEG")
    sample = {
        "region": [0, 0, 96, 96],
        "image": image.getvalue(),
        "nodes": [{"id": 1, "role": 50004, "name": "Sample", "rect": [0, 0, 96, 96], "focus": False}],
    }
    request = "Use the focus tool on Sample (id 1)."
    if not controls_only:
        request += " Only do so if the picture is orange. Otherwise use the stop tool."
    if planner.choose({"request": request}, sample, sample=True) != ("focus", {"id": 1}):
        raise RuntimeError("NVIDIA did not return the requested sample tool call.")
    return "NVIDIA verified · Sample tool call passed."


def suggest(key, model, image, goal, focused, field_rect, window_size):
    """Plan one step for the owned practice window, using its known field geometry."""
    from PIL import Image

    from .gemini import Step

    with Image.open(io.BytesIO(image)) as picture:
        jpeg = io.BytesIO()
        picture.convert("RGB").save(jpeg, "JPEG")
    planner = Planner("NVIDIA", model)
    planner.session_key = key
    width, height = window_size
    x, y, w, h = field_rect
    obs = {
        "region": [0, 0, width, height],
        "image": jpeg.getvalue(),
        "nodes": [{"id": 1, "role": 50004, "name": "Practice field", "rect": list(field_rect), "focus": focused}],
    }
    request = (
        f"{goal} Use focus on Practice field (id 1) if it is not focused. "
        "When focused, use set_text on id 1 with the exact requested greeting. Never use Save."
    )
    op, args = planner.choose({"request": request}, obs, practice=True)
    base = {"target": "Practice field", "reason": "Follow the practice task"}
    if op == "focus" and args == {"id": 1} and not focused:
        return Step(**base, action="click", x=(x + w / 2) / (width - 1),
                    y=(y + h / 2) / (height - 1), expected_change="Field receives focus")
    if op == "set_text" and args.get("id") == 1 and focused:
        return Step(**base, action="type_text", text=args["text"], expected_change="Field shows the greeting")
    raise RuntimeError("Unexpected NVIDIA practice step.")
