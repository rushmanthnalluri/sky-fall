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
    "redo": "Ctrl+Y",
    "save": "Ctrl+S",
    "copy": "Ctrl+C",
    "paste": "Ctrl+V",
    "cut": "Ctrl+X",
    "select all": "Ctrl+A",
    "enter": "Enter",
    "new line": "Enter",
    "tab": "Tab",
    "shift tab": "Shift+Tab",
    "next field": "Tab",
    "previous field": "Shift+Tab",
    "space": "Space",
    "backspace": "Backspace",
    "delete": "Delete",
    "delete word": "Ctrl+Backspace",
    "escape": "Esc",
    "home": "Home",
    "end": "End",
    "page up": "PageUp",
    "page down": "PageDown",
    "arrow up": "Up",
    "up": "Up",
    "arrow down": "Down",
    "down": "Down",
    "arrow left": "Left",
    "left": "Left",
    "arrow right": "Right",
    "right": "Right",
    "zoom in": "Ctrl+Up",
    "zoom out": "Ctrl+Down",
    "chart left": "Left",
    "chart right": "Right",
    "find": "Ctrl+F",
    "replace": "Ctrl+H",
    "new tab": "Ctrl+T",
    "close tab": "Ctrl+W",
    "reopen tab": "Ctrl+Shift+T",
    "next tab": "Ctrl+Tab",
    "previous tab": "Ctrl+Shift+Tab",
    "address bar": "Ctrl+L",
    "refresh": "Ctrl+R",
    "reload": "Ctrl+R",
    "back": "Alt+Left",
    "forward": "Alt+Right",
    "quick open": "Ctrl+P",
    "command palette": "Ctrl+Shift+P",
}
SHORTCUT_LETTERS = {
    "see": "c",
    "vee": "v",
    "tea": "t",
    "tee": "t",
    "el": "l",
    "are": "r",
    "eff": "f",
    "pea": "p",
    "zed": "z",
    "ex": "x",
    "aye": "i",
}
_DICTATION_REPLACEMENTS = (
    (re.compile(r"\bquestion\s+mark\b", re.IGNORECASE), "?"),
    (re.compile(r"\bexclamation\s+(?:point|mark)\b", re.IGNORECASE), "!"),
    (re.compile(r"\bopen\s+(?:paren|parenthesis)\b", re.IGNORECASE), "("),
    (re.compile(r"\bclose\s+(?:paren|parenthesis)\b", re.IGNORECASE), ")"),
    (re.compile(r"\bnew\s+line\b", re.IGNORECASE), " "),
    (re.compile(r"\bsemi\s*colon\b", re.IGNORECASE), ";"),
    (re.compile(r"\bcomma\b", re.IGNORECASE), ","),
    (re.compile(r"\bperiod\b", re.IGNORECASE), "."),
    (re.compile(r"\bcolon\b", re.IGNORECASE), ":"),
    (re.compile(r"\bunderscore\b", re.IGNORECASE), "_"),
    (re.compile(r"\b(?:hyphen|dash)\b", re.IGNORECASE), "-"),
)
_WINDOW_HINT = "Say list windows, then switch to a window number."
SCROLL = {
    "scroll up": (0, 4),
    "scroll down": (0, -4),
    "scroll left": (-4, 0),
    "scroll right": (4, 0),
}
SPECIAL = {"pageup": "PageUp", "pagedown": "PageDown", "escape": "Esc", "esc": "Esc"}
WAKE = ("skyfall ", "sky fall ", "sky fourth ", "sky full ")
# Vosk merges "skyfall open" across word boundaries on fast or varied voices.
# These prefixes only ever resolve to read-only app launching ("open <app>").
OPEN_MERGED = (
    "sky follow been ",
    "sky follow and ",
    "sky follow open ",
    "sky fall been ",
    "sky follow bin ",
)
OPEN_ALIASES = {
    "whatsup": "whatsapp",
    "whatsapps": "whatsapp",
    "vscode": "visual studio code",
    "files": "file explorer",
    "fileexplorer": "file explorer",
}


def command(text, continuous=False):
    text = " ".join(text.lower().split())
    if text in ("stop", "pause", "wait", "cancel", "undo", "resume", "quiet", "stop talking"):
        return text
    if text.startswith("sky falls ") and text[10:] in (
        "help", "list windows", "practice", "show conversation", "hide conversation", *SCROLL
    ):
        return text[10:]
    for merged in OPEN_MERGED:
        if text.startswith(merged):
            tail = text[len(merged) :].strip()
            return "open " + tail if tail else ""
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


def open_target(name):
    cleaned = re.sub("[^a-z0-9]", "", name.lower())
    return OPEN_ALIASES.get(cleaned, name)


def confirmation(text, confidence, started, armed, expiry):
    return bool(
        armed and armed <= started <= time.monotonic() < expiry and confidence >= 0.94 and text == "confirm"
    )


def format_dictation(text):
    value = re.sub(r"[\r\n\x00]+", " ", text)
    for pattern, symbol in _DICTATION_REPLACEMENTS:
        value = pattern.sub(symbol, value)
    value = re.sub(r"\s+([,.?!:;)])", r"\1", value)
    value = re.sub(r"\(\s+", "(", value)
    value = re.sub(r"\s*([_-])\s*", r"\1", value)
    return " ".join(value.split())


def match(name, choices, hint=_WINDOW_HINT):
    def clean(x):
        return re.sub("[^a-z0-9]", "", x.lower())

    name = clean(name)
    if not name:
        raise RuntimeError("Name a window" if hint == _WINDOW_HINT else "Name a target")
    exact = [v for label, v in choices if clean(label) == name]
    hits = exact or [v for label, v in choices if name in clean(label)]
    unique = list(dict.fromkeys(hits))
    if len(unique) != 1:
        raise RuntimeError(f"No unique match. {hint}" if hint else "No unique match.")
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
        if len(parts) >= 2:
            parts[-1] = SHORTCUT_LETTERS.get(parts[-1], parts[-1])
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
