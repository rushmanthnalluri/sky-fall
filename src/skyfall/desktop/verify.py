import time
from hashlib import blake2s

from PySide6.QtGui import QImage

from skyfall.runtime.surface import gui, identity


def guard(binding):
    h = binding["hwnd"]
    if gui.GetForegroundWindow() != h or identity(h)[0] != binding:
        raise RuntimeError("Target changed")


def settle_focus(binding):
    # UIA SetFocus can briefly report the child Edit HWND as foreground.
    # Wait only for our own descendant. The normal guard still requires the
    # exact bound top-level HWND before any observation or subsequent input.
    for _ in range(10):
        h = gui.GetForegroundWindow()
        if h == binding["hwnd"]:
            return
        if not h or gui.GetAncestor(h, 2) != binding["hwnd"]:
            raise RuntimeError("Target changed")
        child, _ = identity(h)
        if any(child[key] != binding[key] for key in ("pid", "started")):
            raise RuntimeError("Target changed")
        time.sleep(0.005)


def crop(obs, node):
    if not obs["image"]:
        return None
    image = QImage.fromData(obs["image"])
    if image.isNull():
        raise ValueError("Invalid frame")
    x, y, w, h = node["rect"]
    sx = image.width() / obs["region"][2]
    sy = image.height() / obs["region"][3]
    area = image.copy(int(x * sx), int(y * sy), max(1, int(w * sx)), max(1, int(h * sy))).scaled(48, 24)
    return blake2s(area.constBits()).digest()


def verify(surface, binding, pre, node, op):
    end = time.monotonic() + 3
    if op == "focus":
        settle_focus(binding)
    while True:
        guard(binding)
        post = surface.ask(binding)
        guard(binding)
        same = next(
            (
                n
                for n in post["nodes"]
                if n["id"] == node["id"] and n["aid"] == node["aid"] and n["role"] == node["role"]
            ),
            None,
        )
        def text_in(obs, target):
            l, t, w, h = target["rect"]
            return [
                n["name"]
                for n in obs["nodes"]
                if n.get("source") in ("ocr", "both")
                and n["name"]
                and l <= n["rect"][0] + n["rect"][2] // 2 <= l + w
                and t <= n["rect"][1] + n["rect"][3] // 2 <= t + h
            ]

        if (
            op in ("click", "drag", "scroll", "hover", "hold")
            or (op == "shortcut" and node["role"] != 50004)
        ) and (crop(pre, node) != crop(post, node) or pre["stamp"] != post["stamp"]):
            return post
        if op == "set_text":
            unique_target = same or (
                len(
                    [
                        n
                        for n in post["nodes"]
                        if n["role"] == node["role"]
                        and n["name"] == node["name"]
                        and n["aid"] == node["aid"]
                    ]
                )
                == 1
            )
            if unique_target and (
                post["stamp"] != pre["stamp"]
                or (
                    text_in(pre, node) != text_in(post, node)
                    and crop(pre, node) != crop(post, node)
                )
            ):
                return post
        if op == "focus" and same and same["focus"] and not node["focus"]:
            return post
        if op == "select":
            matches = [
                n
                for n in post["nodes"]
                if n["id"] and all(n[k] == node[k] for k in ("role", "aid", "name"))
            ]
            if len(matches) == 1 and matches[0]["selected"] and not node["selected"]:
                return post
        def focused(obs):
            return [(n["role"], n["aid"], n["name"]) for n in obs["nodes"] if n["focus"] and n["role"] != 50032]

        def tree_sigs(obs):
            return {(n["role"], n["aid"], n["name"]) for n in obs["nodes"] if n["id"]}

        if (
            op in ("invoke", "shortcut")
            and pre["stamp"] != post["stamp"]
            and crop(pre, node) != crop(post, node)
        ) and (
            same is None
            or same["focus"] != node["focus"]
            or same["name"] != node["name"]
            or focused(pre) != focused(post)
            or (node["role"] == 50032 and tree_sigs(pre) != tree_sigs(post))
        ):
            return post
        if time.monotonic() > end:
            raise RuntimeError("No verified change. Stopped without retry.")
        time.sleep(0.15)
