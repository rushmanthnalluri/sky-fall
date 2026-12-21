from pathlib import Path

from .planner import validate

_SAFE_APPS = (
    "code.exe",
    "excel.exe",
    "chrome.exe",
    "explorer.exe",
    "msedge.exe",
    "firefox.exe",
    "notepad.exe",
    "obsidian.exe",
)
_SAFE_NAV_KEYS = {
    "tab",
    "shift+tab",
    "esc",
    "home",
    "end",
    "pageup",
    "pagedown",
    "left",
    "right",
    "up",
    "down",
    "ctrl+f",
}
_USER_SAFE_CHORDS = {
    *_SAFE_NAV_KEYS,
    "ctrl+c",
    "ctrl+a",
    "ctrl+z",
    "ctrl+l",
    "ctrl+t",
    "ctrl+tab",
    "ctrl+shift+tab",
    "ctrl+r",
    "f5",
    "alt+left",
    "alt+right",
}


def decide(app, op, args, node, secret=False, origin="planner"):
    validate(op, args)
    exe = Path(app).name.lower()
    if exe in {
        "cmd.exe",
        "powershell.exe",
        "pwsh.exe",
        "windowsterminal.exe",
        "consent.exe",
        "credentialuibroker.exe",
    }:
        return "deny"
    if op == "activate":
        return "deny"  # Handled by the engine against explicitly granted windows only.
    if op == "tile":
        return "allow" if args["side"] in ("left", "right") else "deny"
    if op in ("click", "hover", "drag", "scroll"):
        if op == "hover" or (op == "scroll" and origin == "user"):
            return "allow"
        return "confirm"
    if not node or node["id"] != args["id"] or node["source"] == "ocr":
        return "deny"
    label = (node["name"] + " " + node["aid"]).lower()
    if any(
        x in label
        for x in (
            "password",
            "credit card",
            "payment",
            "terminal",
            "run as administrator",
            "security code",
            "passkey",
        )
    ):
        return "handoff"
    if op == "focus":
        return "allow"
    if op == "select":
        return "allow" if node["role"] in (50007, 50019, 50024, 50029) else "deny"
    if op == "set_text":
        if node["role"] != 50004 or any(c in args["text"] for c in "\r\n\x00"):
            return "deny"
        if exe == "explorer.exe" and any(x in label for x in ("address", "location", "file name")):
            return "deny"
        if secret:
            return "confirm"
        if exe == "excel.exe" and args["text"].startswith(("=", "+", "-", "@")):
            return "confirm"
        return "allow"
    if op in ("shortcut", "hold") and node["focus"]:
        chord = args["chord"].lower()
        if exe == "adobe premiere pro.exe" and chord in (
            "j",
            "k",
            "l",
            "space",
            "c",
            "v",
            "ctrl+k",
            "ctrl+m",
            "ctrl+z",
            "left",
            "right",
        ):
            return "allow"
        if op == "shortcut" and origin == "user" and chord in _USER_SAFE_CHORDS:
            return "allow"
        if chord in _SAFE_NAV_KEYS and exe in _SAFE_APPS:
            return "allow"
        if chord in ("ctrl+f", "ctrl+h") and exe in ("code.exe", "excel.exe"):
            return "allow"
        if args["chord"] == "Enter":
            if exe == "excel.exe" and (
                node["role"] in (50029, 50028) or node.get("aid") in ("1001", "FormulaBar")
            ):
                return "allow"
            if exe == "slack.exe" and node["role"] in (50004, 50030):
                return "confirm"
        if (
            args["chord"] == "Enter"
            and node["role"] == 50004
            and exe not in ("chrome.exe", "msedge.exe", "excel.exe", "code.exe", "explorer.exe")
        ):
            return "deny"
        return "confirm"
    if op == "invoke" and node["role"] in (50000, 50011):
        if node["name"].casefold() in (
            "delete",
            "send",
            "submit",
            "upload",
            "save",
            "replace",
            "overwrite",
            "post",
            "share",
            "publish",
            "remove",
        ):
            return "confirm"
        if node["name"].casefold() in (
            "cancel",
            "back",
            "next page",
            "find",
            "search options",
            "expand",
            "collapse",
        ):
            return "allow"
        if node["name"] and (
            exe
            in (
                "adobe premiere pro.exe",
                "excel.exe",
                "code.exe",
                "chrome.exe",
                "msedge.exe",
                "explorer.exe",
                "slack.exe",
            )
            or any(
                t in label
                for t in ("buy", "sell", "order", "transfer", "close position", "trade", "export", "submit")
            )
        ):
            return "confirm"
    return "deny"
