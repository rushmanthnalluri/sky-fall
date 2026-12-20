import re
import time
from pathlib import Path

PRO = {
    "play pause": "Space",
    "play": "L",
    "reverse": "J",
    "shuttle stop": "K",
    "razor": "C",
    "selection tool": "V",
    "cut here": "Ctrl+K",
    "export media": "Ctrl+M",
    "ripple trim left": "Q",
    "ripple trim right": "W",
}
KEYS = {
    "undo": "Ctrl+Z",
    "save": "Ctrl+S",
    "next field": "Tab",
    "previous field": "Shift+Tab",
    "escape": "Esc",
    "zoom in": "Ctrl+Up",
    "zoom out": "Ctrl+Down",
    "chart left": "Left",
    "chart right": "Right",
    "find": "Ctrl+F",
    "replace": "Ctrl+H",
}
SCROLL = {
    "scroll up": (0, 4),
    "scroll down": (0, -4),
    "scroll left": (-4, 0),
    "scroll right": (4, 0),
}
SPECIAL = {"pageup": "PageUp", "pagedown": "PageDown", "escape": "Esc", "esc": "Esc"}
WAKE = ("skyfall ", "sky fall ", "sky fourth ", "sky full ")


def command(text, continuous=False):
    text = " ".join(text.lower().split())
    if text in ("stop", "pause", "wait", "cancel", "undo", "resume"):
        return text
    if text.startswith("sky falls ") and text[10:] in (
        "help", "list windows", "practice", "show conversation", "hide conversation", *SCROLL
    ):
        return text[10:]
    for word in WAKE:
        if text.startswith(word):
            text = text[len(word) :]
            break
    else:
        if not continuous:
            return ""
    # The offline English recognizer regularly hears the isolated letter S
    # as "us". This exact shortcut still needs the normal action approval.
    return "press control s" if text == "press control us" else text


def confirmation(text, confidence, started, armed, expiry):
    return bool(
        armed and armed <= started <= time.monotonic() < expiry and confidence >= 0.94 and text == "confirm"
    )


def match(name, choices):
    def clean(x):
        return re.sub("[^a-z0-9]", "", x.lower())

    name = clean(name)
    if not name:
        raise RuntimeError("Name a window")
    exact = [v for label, v in choices if clean(label) == name]
    hits = exact or [v for label, v in choices if name in clean(label)]
    unique = list(dict.fromkeys(hits))
    if len(unique) != 1:
        raise RuntimeError("No unique match. Say list windows, then switch to a window number.")
    return unique[0]


def shortcut(app, text):
    if Path(app).name.lower() == "adobe premiere pro.exe" and text in PRO:
        return PRO[text]
    if text in KEYS:
        return KEYS[text]
    if text.startswith("press "):
        parts = (
            text[6:]
            .replace("control", "ctrl")
            .replace("page up", "pageup")
            .replace("page down", "pagedown")
            .replace("arrow ", "")
            .split()
        )
        if not parts or any(p not in ("ctrl", "alt", "shift") for p in parts[:-1]):
            raise RuntimeError("Unknown key")
        if parts[-1] not in {
            "space",
            "enter",
            "tab",
            "esc",
            "escape",
            "backspace",
            "delete",
            "left",
            "right",
            "up",
            "down",
            "home",
            "end",
            "pageup",
            "pagedown",
        } and not re.fullmatch(r"[a-z0-9]|f(?:[1-9]|1[0-2])", parts[-1]):
            raise RuntimeError("Key unclear. Use save or a named command.")
        return "+".join(SPECIAL.get(p, p.title()) for p in parts)
    return None
