"""Resolve explicit YouTube music requests without sending screenshots to a planner."""

import asyncio
import json
import re
import unicodedata
from urllib.parse import parse_qs, urlsplit

import httpx


def song_query(search_url: str) -> str:
    query = parse_qs(urlsplit(search_url).query)["search_query"][0]
    query = re.sub(r"^(?:the |a )?(?:song|track|music video)\b[ ,:]*", "", query, flags=re.I)
    return query.strip(' ,."')


def _words(text: str) -> tuple[str, ...]:
    normalized = unicodedata.normalize("NFKD", text.casefold())
    plain = "".join(c for c in normalized if not unicodedata.combining(c))
    return tuple(re.findall(r"[^\W_]+", plain.replace("’", "").replace("'", "")))


_LIVE_MUSIC_QUERY_WORDS = frozenset(
    {"a", "an", "the", "some", "live", "music", "stream", "streams", "radio", "channel", "video", "videos"}
)


def is_live_music_query(query: str) -> bool:
    words = _words(query)
    return "live" in words and "music" in words and set(words) <= _LIVE_MUSIC_QUERY_WORDS


def _candidate(video, *, live=False):
    video_id = video["videoId"]
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
        return None
    allowed_badges = (
        {"BADGE_STYLE_TYPE_VERIFIED_ARTIST", "BADGE_STYLE_TYPE_VERIFIED"}
        if live
        else {"BADGE_STYLE_TYPE_VERIFIED_ARTIST"}
    )
    if not any(b.get("metadataBadgeRenderer", {}).get("style") in allowed_badges for b in video.get("ownerBadges", [])):
        return None
    if live:
        if not any(
            b.get("metadataBadgeRenderer", {}).get("style") == "BADGE_STYLE_TYPE_LIVE_NOW"
            for b in video.get("badges", [])
        ):
            return None
        title = _words(" ".join(r["text"] for r in video["title"]["runs"]))
        if set(title).intersection(
            {
                "music",
                "radio",
                "songs",
                "beats",
                "lofi",
                "jazz",
                "playlist",
                "mix",
                "chill",
                "ambient",
                "classical",
                "instrumental",
            }
        ):
            return video_id, title, ()
        return None
    duration = video["lengthText"]["simpleText"]
    if not re.fullmatch(r"\d{1,2}:[0-5]\d", duration) or not int(duration.replace(":", "")):
        return None
    title = " ".join(r["text"] for r in video["title"]["runs"])
    artist = _words(video["ownerText"]["runs"][0]["text"])
    # Remove presentation labels only. Keep distinguishing words such as
    # "live", "cover", "remix" and "acoustic" in the title.
    title = re.sub(
        r"(?i)\s*[\[(]?\b(?:official (?:music )?(?:video|audio|lyric video)|remastered(?: \d{4})?|lyrics?)(?:[\])])?\s*$",
        "",
        title,
    )
    words = _words(title)
    if words[: len(artist)] == artist and len(words) > len(artist):
        words = words[len(artist) :]
    return (video_id, words, artist) if artist and words else None


def select_video(page: str, query: str) -> str | None:
    """Prefer an explicit artist and decline ambiguous title-only matches."""
    marker = re.search(r"\bvar\s+ytInitialData\s*=\s*", page)
    if not marker:
        return None
    try:
        data, _ = json.JSONDecoder().raw_decode(page, marker.end())
        sections = data["contents"]["twoColumnSearchResultsRenderer"]["primaryContents"]["sectionListRenderer"][
            "contents"
        ]
    except (ValueError, KeyError, TypeError, RecursionError):
        return None
    if not isinstance(sections, list):
        return None
    wanted = _words(query)
    live = is_live_music_query(query)
    generic = query.casefold() in {"", "music", "songs", "some music", "some songs", "something"}
    matches = {}
    first_two = {}
    for section in sections:
        try:
            items = section["itemSectionRenderer"]["contents"]
        except (TypeError, KeyError):
            continue
        if not isinstance(items, list):
            continue
        for item in items:
            try:
                candidate = _candidate(item["videoRenderer"], live=live)
            except (KeyError, IndexError, TypeError, AttributeError):
                continue
            if not candidate:
                continue
            video_id, title, artist = candidate
            url = "https://www.youtube.com/watch?v=" + video_id
            if live or generic:
                return url
            if wanted in (title + ("by",) + artist, artist + title, title + artist):
                return url
            if wanted == title:
                matches.setdefault(artist, url)
                if len(first_two) < 2:
                    first_two.setdefault(video_id, artist)
    # A distant cover should not veto two distinct top exact matches from
    # the same official artist. A split at the top needs clarification.
    if len(matches) == 1 or (len(first_two) == 2 and len(set(first_two.values())) == 1):
        return next(iter(matches.values()))
    return None


async def resolve(search_url: str) -> str | None:
    query = song_query(search_url)
    try:
        async with asyncio.timeout(25), httpx.AsyncClient(timeout=18) as client:
            async with client.stream(
                "GET", "https://www.youtube.com/results", params={"search_query": query or "music"}
            ) as response:
                response.raise_for_status()
                body = bytearray()
                async for block in response.aiter_bytes():
                    if len(body) + len(block) > 5_000_000:
                        return None
                    body.extend(block)
        return select_video(body.decode(), query)
    except (TimeoutError, httpx.HTTPError, ValueError, IndexError, KeyError, TypeError, AttributeError, RecursionError):
        return None
