"""Instant commands: a small English grammar matched before any model call.

    open <app or folder>       -> open "<name>"
    scroll up|down [N]         -> scroll X Y 0 DY   (N notches of 3 lines, default 3)
    scroll down a [full] page | page down | scroll up 2 pages | half a page
                               -> scroll X Y 0 DY   (a page is 85% of the frame height)
    next tab | previous tab    -> press control+tab | press control+shift+tab
    zoom in | zoom out         -> press cmd+= | press cmd+-   (ctrl on Windows and Linux)
    find | open the find bar | go back | go forward | reload | new tab | undo
    (and Spanish: buscar en esta página, atrás, adelante, recargar, nueva pestaña, deshacer)
    scroll to top|bottom | select all | reopen closed tab | make bold|italic|underline
    clear marks                -> press shortcuts or clear screen annotations
    click|circle|highlight|mark "<label>"  (when local_ocr=True: resolves unique AX/OCR box)
                               -> press cmd+f | cmd+[ | cmd+] | cmd+r | cmd+t | cmd+z
                                  (ctrl+f, alt+left, alt+right, ctrl+r, ctrl+t, ctrl+z off macOS)
                                  all but undo only in a known browser (is_browser)
    press <key chord>          -> press <chord>
    click | double click | right click   -> at the pointer
    type <text>                -> type "<text>"
    again | a little more      -> within 15 s of a scroll: the same scroll
                                  (a little more: half of it)
    another page | one more page -> the same scroll again within 15 s, else one page down

A match becomes ordinary command lines. The session runs them through the
safety gate and its mode (dry-run, background, drive) exactly like lines a
model wrote. Anything else, including a phrase that only looks like one of
these ("open the settings and turn on dark mode", "type a reply to Anna"),
returns None and goes to the model as before. No model, network or key is
needed for a match.
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass

from .act.keys import parse_combo
from .platforms import resolve_platform
from .commands import MAX_TYPE_CHARS, quote
from .commands import MAX_OPEN_CHARS as MAX_LINK_CHARS
from .open_links import instant_link, link_error

REPEAT_WINDOW_S = 15.0
NOTCH_PX = 120  # one scroll notch: 3 lines of 40 px in screenshot space
DEFAULT_NOTCHES = 3
MAX_NOTCHES = 30
MAX_OPEN_CHARS = 60
PAGE_FRACTION = 0.85  # a page: this much of the frame height, so a little context stays
MAX_PAGES = 10

# Words that make a phrase a task for the model rather than an instant command.
_TASKY = re.compile(
    r"\b(and|then|in|into|on|onto|to|with|for|from|at|about|after|before|until|so|that|which|if)\b|[,;:!?]", re.I
)
_ARTICLE = re.compile(r"^(a|an|the|my|some|this|that|new)\b", re.I)
_OPEN_NAME = re.compile(r"^[\w .'&+~/-]+$")
_POLITE = re.compile(r"^(?:please\s+|hey\s+skyfall[,\s]+|skyfall[,\s]+|can you\s+|could you\s+)+", re.I)
# For trailing words (also app, folder and key below), match only the last
# separator and strip the rest. On a miss, \s+ retries at every space in a run.
_PLEASE_SUFFIX = re.compile(r"\splease[.!]*$", re.I)
_SCROLL = re.compile(
    r"^scroll\s+(up|down)(?:\s+(?:by\s+)?(\d{1,3})(?:\s+(?:times|notches|steps|lines))?|\s+(a\s+(?:little\s+)?bit|a\s+little|a\s+lot|more))?$",
    re.I,
)
_NUM = {"a": 1, "one": 1, "1": 1, "two": 2, "three": 3, "four": 4, "five": 5}
_PAGE_SCROLL = re.compile(
    r"^(?:scroll|go|move)\s+(up|down)\s+(?:by\s+)?"
    r"(?:(half)\s+(?:a\s+|of\s+a\s+)?|(a|one|two|three|four|five|\d{1,2})\s+(?:full\s+|whole\s+|entire\s+)?)"
    r"(?:page|screen)s?$",
    re.I,
)
_PAGE_KEY = re.compile(r"^page\s+(up|down)$", re.I)
_ANOTHER_PAGE = re.compile(r"^(?:another|one\s+more|next)\s+(?:full\s+)?(?:page|screen)$|^another(?:\s+one)?$", re.I)
_TAB = re.compile(r"^(?:(?:go|switch)\s+to\s+)?(?:the\s+)?(next|previous|prev)\s+tab$", re.I)
_ZOOM = re.compile(r"^zoom\s+(in|out)$", re.I)
_CLICK = re.compile(r"^(?:(double|right)[\s-]+)?click(?:\s+(?:here|there|it|that))?$", re.I)
# Common app shortcuts, English and Spanish, by exact phrasing only: anything
# longer ("find Jev on this page", "go back to the inbox") goes to the model.
# Each is one key chord, so nothing is typed and no text field is involved.
_SHORTCUT_PHRASES = {
    "find": (
        r"find|find\s+(?:on|in)\s+(?:this\s+|the\s+)?page|(?:open|show)\s+(?:the\s+)?find(?:\s+bar)?"
        r"|search\s+(?:on\s+)?(?:this|the)\s+page"
        r"|abr[ea]\s+(?:la\s+)?barra\s+de\s+b[uú]squeda|buscar\s+en\s+(?:la|esta)\s+p[aá]gina"
    ),
    "back": r"(?:go\s+)?back|go\s+back\s+a\s+page|(?:ir\s+)?atr[aá]s|vuelve\s+atr[aá]s|volver(?:\s+atr[aá]s)?|regresar",
    "forward": r"go\s+forward|(?:ir\s+)?adelante|avanzar",  # a bare "forward" could mean an email
    "reload": (
        r"(?:reload|refresh)(?:\s+(?:the|this)\s+page)?"
        r"|(?:recarga|recargar|actualiza|actualizar)(?:\s+(?:la|esta)\s+p[aá]gina)?"
    ),
    "new_tab": r"(?:open\s+)?(?:a\s+)?new\s+tab|(?:abr[ea]\s+)?(?:una\s+)?nueva\s+pesta[nñ]a",
    "reopen_tab": r"reopen\s+(?:the\s+)?(?:last\s+|closed\s+)?tab|reopen\s+closed\s+tab",
    "scroll_top": r"(?:scroll|go|jump)\s+to\s+(?:the\s+)?top",
    "scroll_bottom": r"(?:scroll|go|jump)\s+to\s+(?:the\s+)?bottom",
    "select_all": r"select\s+all(?:\s+(?:text|of\s+it|everything))?",
    "bold": r"(?:make\s+(?:this\s+|it\s+)?|toggle\s+)bold|bold\s+(?:that|this|selection)",
    "italic": r"(?:make\s+(?:this\s+|it\s+)?|toggle\s+)italic|italicize\s+(?:that|this|selection)",
    "underline": r"(?:make\s+(?:this\s+|it\s+)?|toggle\s+)underline|underline\s+(?:that|this|selection)",
    "undo": r"undo(?:\s+(?:that|it|this))?|deshac(?:er|e)(?:\s+eso)?",
}
_SHORTCUT = re.compile("^(?:" + "|".join(f"(?P<{name}>{rx})" for name, rx in _SHORTCUT_PHRASES.items()) + ")$", re.I)
# These keys mean something else outside a browser: cmd+r is Run in Xcode and
# Reply in Mail, cmd+[ outdents in code editors, cmd+t opens the Fonts panel
# in Mail, cmd+f finds in the source, not on a page. They run locally only
# when the app input goes to is a known browser; anywhere else (or when the
# brain does not know the app) the phrase goes to the model. Undo is global.
BROWSER_ONLY = frozenset({"find", "back", "forward", "reload", "new_tab", "reopen_tab"})
# Browser app names as the clients report them (macOS localizedName, the
# Windows and Linux target's name), lowercased, without ".exe".
_BROWSER_NAMES = frozenset(
    {
        "chrome",
        "msedge",
        "edge",
        "arc",
        "orion",
        "zen",
        "zen browser",
        "duckduckgo",
        "librewolf",
        "tor browser",
        "mullvad browser",
        "waterfox",
        "floorp",
        "vivaldi",
        "sigmaos",
        "dia",
        "comet",
        "thorium",
        "yandex",
        "whale",
        "naver whale",
        "epiphany",
        "gnome web",
        "konqueror",
    }
)
# Families with channels and editions: "Google Chrome Canary", "Firefox
# Developer Edition", "Safari Technology Preview", "Microsoft Edge Beta".
_BROWSER_FAMILY = re.compile(
    r"^(?:google\s+chrome|chromium|microsoft\s+edge|mozilla\s+firefox|firefox|safari|brave(?:\s+browser)?|opera)"
    r"(?:\s.*)?$"
)


def is_browser(app: str | None) -> bool:
    """True when `app` (a reported or target app name) is a known web browser."""
    if not isinstance(app, str):
        return False
    name = re.sub(r"\.exe$", "", app.strip().lower()).strip()
    return name in _BROWSER_NAMES or bool(_BROWSER_FAMILY.match(name))


def _shortcut_keys(name: str, platform: str | None) -> tuple[str, ...]:
    mac = resolve_platform(platform) == "macos"
    if name == "back":
        return ("cmd", "[") if mac else ("alt", "left")
    if name == "forward":
        return ("cmd", "]") if mac else ("alt", "right")
    if name == "scroll_top":
        return ("cmd", "up") if mac else ("control", "home")
    if name == "scroll_bottom":
        return ("cmd", "down") if mac else ("control", "end")
    if name == "reopen_tab":
        return ("cmd" if mac else "control", "shift", "t")
    key = {
        "find": "f",
        "reload": "r",
        "new_tab": "t",
        "undo": "z",
        "select_all": "a",
        "bold": "b",
        "italic": "i",
        "underline": "u",
    }[name]
    return ("cmd" if mac else "control", key)


_CLEAR_MARKS = re.compile(r"^(?:clear|erase|remove|hide)\s+(?:all\s+|the\s+)?(?:marks|drawings|annotations)$", re.I)
_QUOTED_SPAN = re.compile(r'"[^"]*"|\'[^\']*\'|“[^”]*”')
_WITHDRAWN_PHRASES = (
    "never mind",
    "nevermind",
    "forget it",
    "cancel that",
    "scratch that",
    "wait no",
    "actually no",
    "disregard",
    "disregard that",
    "abort that",
    "don't do that",
    "dont do that",
    "do not do that",
    "don't click that",
    "don't open that",
    "don't type that",
    "don't send that",
    "unless you can't",
    "or never mind",
)


def withdrawn(text: str) -> bool:
    """True when an utterance withdraws or cancels itself ('never mind', 'scratch that', ...)."""
    if not isinstance(text, str) or len(text) > MAX_TYPE_CHARS + 64:
        return False
    stripped = " ".join(_QUOTED_SPAN.sub(" ", text).split()).rstrip(".!? ")
    if not stripped:
        return False
    low = stripped.lower()
    return any(low == p or low.endswith((" " + p, "," + p, ";" + p)) for p in _WITHDRAWN_PHRASES)


def _clean_locate_label(raw: str, *, allow_on: bool = False) -> str | None:
    s = raw.strip()
    if q := _quoted(s):
        label = " ".join(q.split())
        return label if 1 <= len(label) <= 64 and label.isprintable() else None
    if allow_on:
        s = re.sub(r"^on\s+", "", s, flags=re.I)
    s = re.sub(r"^(?:the|my)\s+", "", s, flags=re.I)
    s = re.sub(r"\s+(?:button|link|tab|menu|item|icon|field|box)$", "", s, flags=re.I).strip()
    if (
        not s
        or len(s) > 48
        or len(s.split()) > 5
        or not s.isprintable()
        or s.lower() in {"here", "there", "it", "that", "this", "one", "something", "anything"}
        or _TASKY.search(s)
        or _ARTICLE.match(s)
    ):
        return None
    return s


_REPEAT = re.compile(
    r"^(?:(again|once\s+more|one\s+more\s+time|keep\s+going|keep\s+scrolling|scroll\s+more|more)"
    r"|((?:a\s+)?(?:little|tiny|bit|wee)(?:\s+bit)?\s+more))$",
    re.I,
)


class InstantError(ValueError):
    """A matched command that cannot run here; the message is for the user."""


@dataclass(frozen=True)
class Intent:
    kind: str  # open | scroll | press | click | type | repeat | clear | locate | locate_type | notepad
    text: str = ""  # open: the name; type/locate: label or text
    value: str = ""  # locate_type: text to type after clicking label
    keys: tuple[str, ...] = ()
    dx: int = 0
    dy: int = 0
    button: str = "left"
    count: int = 1
    scale: float = 1.0  # repeat: 1 = again, 0.5 = a little more
    pages: float = 0.0  # scroll: signed pages (down > 0); plan() turns it into pixels of the frame


def _quoted(s: str) -> str | None:
    s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'“":
        return s[1:-1]
    if len(s) >= 2 and s[0] == "“" and s[-1] == "”":
        return s[1:-1]
    return None


WINDOWS_SITES = {
    "youtube": "https://www.youtube.com/",
    "you tube": "https://www.youtube.com/",
    "youtube music": "https://music.youtube.com/",
    "google": "https://www.google.com/",
    "gmail": "https://mail.google.com/",
    "github": "https://github.com/",
    "google maps": "https://maps.google.com/",
    "google drive": "https://drive.google.com/",
}


def windows_request(text: str) -> str:
    """Remove a spoken salutation only before an explicit command."""
    return _POLITE.sub("", re.sub(r"^(?:hello|halo|hi|hey)[, !]+", "", text.strip(), flags=re.I))


def live_music_layout(text: str) -> str | None:
    """Return the music side only for an explicit two-window request."""
    if not text.isprintable() or withdrawn(text) or len(text) > 300:
        return None
    request = windows_request(text).casefold().rstrip(" .!?")
    request = re.sub(r"[, ]+", " ", request).removesuffix(" please")
    side = r"(?:(?:on|to|in) )?(?:the |my )?(left|right)(?: side| half)?(?: of (?:(?:my|the) )?(?:screen|display|monitor))?"
    app = r"(?:(?:open|launch|start|put) )?(?:google )?anti[ -]?gravity(?: app)?"
    music_verb = (
        r"(?:(?:search(?: for)? (?:some |a )?live music(?: (?:stream|radio|video))? (?:and )?(?:then )?)?"
        r"(?:play|stream|put on) (?:some |a )?live music(?: (?:stream|radio|video))?(?: on you ?tube)?)"
    )
    music = r"(?:(?:open|launch|start|go to) )?(?:you ?tube(?:\.com)? (?:(?:and )?(?:then )?)?)?" + music_verb
    music_clauses = (
        music + " " + side,
        side + " " + music,
        r"(?:open|launch|start|go to) you ?tube " + side + r" (?:and )?(?:then )?" + music_verb,
    )
    app_clauses = (side + " " + app, app + " " + side)
    sep = r" (?:and (?:then )?|then )?"
    for first in music_clauses:
        for tail in app_clauses:
            match = re.fullmatch(first + sep + tail, request)
            if match and match[1] != match[2]:
                return match[1]
    for first in app_clauses:
        for tail in music_clauses:
            match = re.fullmatch(first + sep + tail, request)
            if match and match[1] != match[2]:
                return match[2]
    return None


def youtube_request(text: str) -> tuple[str, bool] | None:
    """Return a fixed-origin search URL and whether playback was requested."""
    from urllib.parse import urlencode
    from .redact import redact

    if withdrawn(text) or not text.isprintable():
        return None
    request = re.sub(r",?\s+please$", "", windows_request(text).rstrip(" .?!"), flags=re.I)
    if re.fullmatch(r"play (?:some |a )?live music(?: (?:stream|radio|video))?", request, re.I):
        request += " on YouTube"
    search_and_play = re.fullmatch(
        r"(?:(?:open|launch|start|go to)\s+)?you\s*tube(?:\.com)?[, ]+(?:and\s+)?(?:then\s+)?"
        r"(?:search(?:\s+for)?|find)\s+(.+?)[, ]+(?:and\s+)?(?:then\s+)?play(?:\s+(?:it|that|the\s+(?:song|track|video|stream)))?(?:\s+on\s+you\s*tube)?",
        request,
        re.I,
    )
    if search_and_play:
        action, query = "play", search_and_play[1].strip()
    else:
        match = re.fullmatch(
            r"(?:(?:open|launch|start|go to)\s+)?you\s*tube(?:\.com)?[, ]+(?:and\s+)?(?:then\s+)?"
            r"(play|search(?: for)?|find)\s+(.+)",
            request,
            re.I,
        ) or re.fullmatch(r"(play|search(?: for)?|find)\s+(.+?)\s+on\s+you\s*tube", request, re.I)
        if not match:
            return None
        action, query = match[1].casefold(), match[2].strip()

    if (
        not query
        or len(query) > 140
        or redact(query) != query
        or re.search(
            r"(?i)\b(?:and (?:then|send|type|open|delete|post|share|on (?:the )?(?:left|right))|do not|don't|cancel|stop|instead|password|passcode)\b|https?://",
            query,
        )
    ):
        return None
    url = "https://www.youtube.com/results?" + urlencode({"search_query": query})
    return url, action == "play"


def match(
    text: str,
    *,
    last_scroll: tuple[float, int, int] | None = None,
    now: float | None = None,
    platform: str | None = None,
    app: str | None = None,
    ocr: bool = False,
) -> Intent | None:
    """The instant command `text` asks for, or None (send it to the model).

    `last_scroll` is (time, dx, dy) of the last scroll that ran in this
    session; "again" and "a little more" match only within 15 s of it.
    `platform` (session.create; None: the brain's own OS): zoom uses ctrl off macOS.
    `app` is the app input goes to (the target app, else the frontmost app
    the client reports; None: unknown). Find, back, forward, reload and new
    tab match only when it is a known browser (BROWSER_ONLY).
    `ocr`: when True, matches short `click|circle|highlight|mark "<label>"` and
    `find "<label>" then type "<text>"` locally via AX/OCR before calling a model.
    """
    if not isinstance(text, str) or "\n" in text.strip() or len(text) > MAX_TYPE_CHARS + 16:
        return None
    if withdrawn(text):
        return None
    # Do this before stripping sentence punctuation: a final dot or ! may
    # belong to the address. Keep multi-part requests on the planner path.
    request = _POLITE.sub("", text.strip())
    if platform == "windows":
        spoken = windows_request(text)
        if re.match(r"^(?:open|start|launch|go to)\s+", spoken, re.I):
            request = re.sub(r"^(?:start|launch|go to)\s+", "open ", spoken, flags=re.I)
        if (media := youtube_request(text)) and not media[1]:
            return Intent("open", text=media[0])
        if re.match(r"open\s+", request, re.I):
            request = re.sub(r",?\s+please[.!?]*$", "", request, flags=re.I)
        if site := re.fullmatch(r"open\s+(?:the\s+)?(.+?)(?:\s+app)?[.?!]*", request, re.I):
            if url := WINDOWS_SITES.get(site[1].casefold()):
                return Intent("open", text=url)
        if re.fullmatch(r"open\s+[\w .-]+\?", request, re.I):
            request = request[:-1]
    if please := _PLEASE_SUFFIX.search(request):
        request = request[: please.start()].rstrip().removesuffix(",")
    if platform == "windows" and (
        note := re.fullmatch(
            r"(?:open|launch|start)\s+(?:the\s+)?note\s*pad[, ]+(?:and\s+)?(?:then\s+)?(?:type|write)\s+(.+)",
            request,
            re.I,
        )
    ):
        value = note[1].removesuffix(".").strip()
        value = _quoted(value) or value
        if value and len(value) <= 1000 and not re.search(r"[\n\r]|\band then\b", value, re.I):
            return Intent("notepad", text=value)
        return None
    if match_open := re.fullmatch(r"open\s+(.+)", request, re.I):
        rest = match_open[1]
        quoted = _quoted(rest)
        if quoted is not None or not any(c.isspace() for c in rest):
            link = instant_link(quoted or rest)
            # A dictated sentence ends in a full stop: "Open Amazon.com."
            # Retry an unquoted bare name without one trailing period, and
            # keep the result only when it is an https link to a host with a
            # real TLD. Quoted addresses and anything with a path, query or
            # fragment keep the period, which may belong to the address.
            # App names win: "Notes." and "Safari.app." are no host, so they
            # stay app names below. The retry runs before accepting a
            # scheme-like reading ("example.org:8443." reads as a scheme).
            if (
                quoted is None
                and rest.endswith(".")
                and not any(c in rest for c in "/#?")
                and (link is None or not link.startswith("https://"))
            ):
                retry = instant_link(rest[:-1])
                if retry is not None and retry.startswith("https://"):
                    link = retry
            if link:
                return Intent("open", text=link)
    s = request.replace("’", "'").rstrip(" .!").strip()
    if not s:
        return None
    low = s.lower()
    # Split the verb on any whitespace run, not just a literal space: pasted
    # or dictated text may carry a tab or nonbreaking space after the verb
    # ("press\tcmd+t"), which must not send the command to the model (#422).
    verb_match = re.match(r"^(\S+)(?:\s+(.*))?$", s, re.S)
    if verb_match is None:
        return None
    verb = verb_match.group(1).lower()
    rest = (verb_match.group(2) or "").strip()

    # Quoted words are text to act on, never a shortcut ("search 'undo'").
    if not any(q in s for q in "\"'“”‘«»"):
        # Dictation and some keyboards send decomposed accents ("atra" plus a
        # combining acute), which the phrases below never match. Normalise
        # only this copy: the text that gets typed must stay as it was sent.
        m = _SHORTCUT.match(unicodedata.normalize("NFC", low).lstrip("¡¿").strip())
        if m and m.lastgroup:
            if m.lastgroup in BROWSER_ONLY and not is_browser(app):
                # Not here, and not as anything else either: "open the find
                # bar" must not become `open "find bar"`.
                return None
            return Intent("press", keys=_shortcut_keys(m.lastgroup, platform))
        if _CLEAR_MARKS.match(low):
            return Intent("clear")

    if verb == "type" and rest:
        q = _quoted(rest)
        if q is not None:
            body = q
        else:
            # Unquoted: literal text only when it does not read like a task
            # ("type a reply to Anna" goes to the model; quote it to type it).
            body = rest
            if _ARTICLE.match(body) or _TASKY.search(body):
                return None
        if not body or len(body) > MAX_TYPE_CHARS or "\n" in body or not body.isprintable():
            return None
        return Intent("type", text=body)

    if verb == "open" and rest:
        name = re.sub(r"^(the|my)\s+", "", rest, flags=re.I).strip()
        name = re.sub(r"\s(app|application)$", "", name, flags=re.I).strip()
        name = re.sub(r"\sfolder$", "", name, flags=re.I).strip()
        if (
            not name
            or len(name) > MAX_OPEN_CHARS
            or len(name.split()) > 4
            or not _OPEN_NAME.match(name)
            or _ARTICLE.match(name)
            or _TASKY.search(name)
            or name.lower() in {"tab", "window", "it", "this", "that", "up", "a new tab", "new tab"}
        ):
            return None
        return Intent("open", text=name)

    m = _SCROLL.match(low)
    if m:
        sign = 1 if m.group(1) == "down" else -1
        notches = DEFAULT_NOTCHES
        if m.group(2):
            notches = int(m.group(2))
            if not 1 <= notches <= MAX_NOTCHES:
                return None
        elif m.group(3):
            word = m.group(3)
            notches = 8 if "lot" in word else DEFAULT_NOTCHES if word == "more" else 1
        return Intent("scroll", dy=sign * notches * NOTCH_PX)

    m = _PAGE_SCROLL.match(low)
    if m:
        sign = 1 if m.group(1) == "down" else -1
        if m.group(2):
            return Intent("scroll", pages=sign * 0.5)
        n = _NUM.get(m.group(3)) or int(m.group(3))
        if not 1 <= n <= MAX_PAGES:
            return None
        return Intent("scroll", pages=float(sign * n))

    m = _PAGE_KEY.match(low)
    if m:
        return Intent("scroll", pages=1.0 if m.group(1) == "down" else -1.0)

    if _ANOTHER_PAGE.match(low):
        if last_scroll is not None and now is not None:
            t, dx, dy = last_scroll
            if 0 <= now - t <= REPEAT_WINDOW_S and (dx or dy):
                return Intent("repeat", dx=dx, dy=dy)
        if low.startswith("another") and "page" not in low and "screen" not in low:
            return None  # a bare "another" means nothing without a scroll just before
        return Intent("scroll", pages=1.0)

    m = _TAB.match(low)
    if m:
        keys = ("control", "tab") if m.group(1) == "next" else ("control", "shift", "tab")
        return Intent("press", keys=keys)

    m = _ZOOM.match(low)
    if m:
        shortcut = "cmd" if resolve_platform(platform) == "macos" else "control"  # ctrl on Windows and Linux
        return Intent("press", keys=(shortcut, "=") if m.group(1) == "in" else (shortcut, "-"))

    if verb == "press" and rest:
        chord = re.sub(r"^(the\s+)", "", rest, flags=re.I)
        chord = re.sub(r"\s(key|keys)$", "", chord, flags=re.I).strip()
        words = chord.replace("+", " ").split()
        if not words or len(words) > 5:
            return None
        keys = parse_combo("+".join(words))
        if keys is None:
            return None
        return Intent("press", keys=tuple(keys))

    m = _CLICK.match(low)
    if m:
        modifier = m.group(1)
        if modifier == "double":
            return Intent("click", count=2)
        if modifier == "right":
            return Intent("click", button="right")
        return Intent("click")

    if ocr and len(s) < 256:
        if (" then " in low or " and " in low) and (" type " in low or " enter " in low or " write " in low):
            chain = re.match(
                r"^(?:find|click|select)\s+([^\n]+?)\s+(?:and|then)\s+(?:type|enter|write)\s+(.+)$",
                s,
                re.I,
            )
            if chain:
                label = _clean_locate_label(chain.group(1), allow_on=True)
                raw_body = chain.group(2).strip()
                qb = _quoted(raw_body)
                body = qb if qb is not None else raw_body
                if (
                    label
                    and body
                    and len(body) <= MAX_TYPE_CHARS
                    and "\n" not in body
                    and body.isprintable()
                    and (qb is not None or not (_ARTICLE.match(body) or _TASKY.search(body)))
                ):
                    return Intent("locate_type", text=label, value=body)
        lm = re.match(
            r"^(double[\s-]+click|right[\s-]+click|click|circle|highlight|mark|point\s+(?:at|to))\s+(.+)$",
            s,
            re.I,
        )
        if lm:
            head = lm.group(1).lower()
            gesture = (
                "double"
                if head.startswith("double")
                else "right"
                if head.startswith("right")
                else "point"
                if head.startswith("point")
                else head
            )
            label = _clean_locate_label(lm.group(2), allow_on=gesture in ("click", "double", "right"))
            if label:
                return Intent("locate", text=label, button=gesture)

    m = _REPEAT.match(low)
    if m and last_scroll is not None and now is not None:
        t, dx, dy = last_scroll
        if 0 <= now - t <= REPEAT_WINDOW_S and (dx or dy):
            return Intent("repeat", dx=dx, dy=dy, scale=0.5 if m.group(2) else 1.0)
    return None


def _scaled(v: int, k: float) -> int:
    """`v` times `k`, at least one 40 px line, same direction."""
    if not v:
        return 0
    return int(math.copysign(max(40, round(abs(v) * k)), v))


def plan(intent: Intent, width: int, height: int, pointer: tuple[int, int] | None = None) -> list[str]:
    """Command lines for `intent` on a frame of `width` x `height` pixels.

    `pointer` is the user's pointer in that frame's pixels, or None when it
    is unknown or outside the frame. Scrolls land at the pointer when known
    (the pointer then does not jump), else at the frame centre. A click
    needs the pointer.
    """
    if width <= 0 or height <= 0:
        raise InstantError("no screen frame yet")
    if pointer is not None and not (0 <= pointer[0] < width and 0 <= pointer[1] < height):
        pointer = None
    x, y = pointer if pointer is not None else (width // 2, height // 2)
    k = intent.kind
    if k == "scroll":
        dy = intent.dy
        if intent.pages:
            dy = int(math.copysign(max(NOTCH_PX, round(abs(intent.pages) * height * PAGE_FRACTION)), intent.pages))
        return [f"scroll {x} {y} {intent.dx} {dy}"]
    if k == "repeat":
        return [f"scroll {x} {y} {_scaled(intent.dx, intent.scale)} {_scaled(intent.dy, intent.scale)}"]
    if k == "press":
        return ["press " + "+".join(intent.keys)]
    if k == "type":
        return ["type " + quote(intent.text)]
    if k == "notepad":
        return ['open "Notepad"', "press control+n", "type " + quote(intent.text)]
    if k == "clear":
        return ["clear"]
    if k == "open":
        if error := link_error(intent.text):
            raise InstantError(error)
        if len(intent.text) > MAX_LINK_CHARS:
            raise InstantError(f"open address exceeds {MAX_LINK_CHARS} characters")
        return ["open " + quote(intent.text)]
    if k == "click":
        if pointer is None:
            raise InstantError(
                "Point at what to click, then hold the talk keys and say “click”: "
                "the pointer is not over the screen Skyfall sees."
            )
        if intent.count == 2:
            return [f"double {x} {y}"]
        return [f"click {x} {y}" + (" right" if intent.button == "right" else "")]
    raise InstantError(f"unknown instant command {k!r}")


def pointer_in_frame(gx: float, gy: float, frame, displays: dict) -> tuple[int, int] | None:
    """Global Quartz point -> pixels of `frame`, or None when outside it.

    A cropped frame (target-app capture) carries `region` [x, y, w, h] in
    global points; a whole-display frame maps through its display's origin
    and size from `session.create`.
    """
    if not (isinstance(gx, (int, float)) and isinstance(gy, (int, float)) and math.isfinite(gx) and math.isfinite(gy)):
        return None
    region = frame.meta.get("region")
    if isinstance(region, list) and len(region) == 4 and all(isinstance(v, (int, float)) for v in region):
        ox, oy, w_pt, h_pt = region
    else:
        d = displays.get(frame.meta.get("display"))
        if not d:
            return None
        try:
            ox, oy = float(d["origin"][0]), float(d["origin"][1])
            w_pt, h_pt = float(d["width_pt"]), float(d["height_pt"])
        except (KeyError, IndexError, TypeError, ValueError):
            return None
    if not (w_pt > 0 and h_pt > 0):
        return None
    lx, ly = gx - ox, gy - oy
    if not (0 <= lx < w_pt and 0 <= ly < h_pt):
        return None
    return int(lx * frame.width / w_pt), int(ly * frame.height / h_pt)
