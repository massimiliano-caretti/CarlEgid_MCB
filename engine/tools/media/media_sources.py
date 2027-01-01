"""
Where the media player gets what it plays (engine/tools/media/player.py).

Only official embeds and direct streams: the BROWSER plays everything (YouTube via youtube-nocookie, Vimeo,
Dailymotion and SoundCloud players, HTML5 audio/video for direct files); the engine never downloads a stream.

  classify_url()     a link -> a media item (YouTube/Vimeo/Dailymotion/SoundCloud page, direct audio/video file)
  resolve_url()      also the links that need a lookup: archive.org items, Apple Podcasts pages, podcast RSS feeds
  search_videos()    YouTube & co. through the existing video search of web_search (engine/tools/web/web.py)
  search_podcasts()  iTunes Search API (no key) -> the podcast's RSS feed -> its episodes (enclosures)
  search_archive()   Internet Archive advancedsearch API (audio and movies collections) -> playable files
  local_items()      a local audio/video file, or the media files of a folder (owner only, path permission rules)

A media item is a plain dict: provider (youtube | vimeo | dailymotion | soundcloud | audio | video), media_id (for
the embeds), url (direct file), source_url (the page), title, subtitle, duration (seconds or None).
HTTP goes through http_client(): tests replace TRANSPORT with an httpx.MockTransport; users connected from the
network reach only public sites (every request and redirect is checked).
"""

from __future__ import annotations

import asyncio
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote, urlparse

import httpx

from engine.core.platform.bounded_download import DownloadTooLarge, read_limited
from engine.core.platform.network import public_only_hooks
from engine.tools.orchestration.presentation import video_provider
from engine.tools.web.rss import FEED_HEADERS, MAX_FEED_BYTES, FeedError, parse_feed

AUDIO_EXTENSIONS = (".mp3", ".m4a", ".aac", ".oga", ".ogg", ".opus", ".wav", ".flac", ".weba")
VIDEO_EXTENSIONS = (".mp4", ".webm", ".m4v", ".mov", ".ogv", ".mkv")
ITUNES_SEARCH_URL = "https://itunes.apple.com/search"
ITUNES_LOOKUP_URL = "https://itunes.apple.com/lookup"
ARCHIVE_SEARCH_URL = "https://archive.org/advancedsearch.php"
ARCHIVE_METADATA_URL = "https://archive.org/metadata/{identifier}"
ARCHIVE_FILE_URL = "https://archive.org/download/{identifier}/{name}"
HTTP_TIMEOUT_S = 20
MAX_RESULTS = 8
MAX_TRACKS = 50               # files of one archive.org item / one local folder put in the queue
MAX_JSON_BYTES = 4 * 1024 * 1024
TRANSPORT: httpx.AsyncBaseTransport | None = None        # tests: httpx.MockTransport
USER_AGENT = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) CarlEgid media player"}


class MediaError(ValueError):
    """Nothing playable was found (the message is for the model)."""


@dataclass
class MediaPick:
    items: list[dict]                                     # the first one is played, the others go to the queue
    others: list[str] = field(default_factory=list)       # other results (one line each) the model can choose from
    origin: str = ""                                      # where it came from (e.g. "podcast feed of ...")


def http_client(restricted: bool) -> httpx.AsyncClient:
    limits = {"event_hooks": public_only_hooks()} if restricted else {}
    return httpx.AsyncClient(timeout=HTTP_TIMEOUT_S, follow_redirects=True, headers=USER_AGENT, transport=TRANSPORT,
                             **limits)


async def get_json(url: str, restricted: bool, params: dict | None = None) -> dict:
    async with http_client(restricted) as client:
        response = await client.get(url, params=params)
        if response.status_code >= 400:
            raise MediaError(f"{urlparse(url).netloc} answered HTTP {response.status_code}")
        if len(response.content) > MAX_JSON_BYTES:
            raise MediaError(f"answer of {urlparse(url).netloc} too large")
        try:
            return response.json()
        except ValueError as exc:
            raise MediaError(f"{urlparse(url).netloc} did not answer with JSON") from exc


def parse_duration(raw) -> float | None:
    """Seconds from 3723, "3723", "62:03" or "1:02:03" (podcast feeds, archive.org), None when unreadable."""
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        if ":" in text:
            total = 0.0
            for part in text.split(":"):
                total = total * 60 + float(part)
            return total
        return float(text)
    except ValueError:
        return None


def media_kind(path_or_url: str) -> str | None:
    """'audio' / 'video' from the file extension of a path or URL, None for anything else."""
    path = urlparse(path_or_url).path.lower() if "://" in path_or_url else path_or_url.lower()
    if path.endswith(AUDIO_EXTENSIONS):
        return "audio"
    if path.endswith(VIDEO_EXTENSIONS):
        return "video"
    return None


def item(provider: str, title: str = "", *, media_id: str = "", url: str = "", source_url: str = "", subtitle: str = "",
         duration: float | None = None) -> dict:
    return {"provider": provider, "media_id": media_id, "url": url, "source_url": source_url or url,
            "title": " ".join((title or "").split())[:200], "subtitle": " ".join((subtitle or "").split())[:120],
            "duration": duration}


# ---------------------------------------------------------------------------
# Links
# ---------------------------------------------------------------------------

def soundcloud_track(url: str) -> str | None:
    """Canonical https://soundcloud.com/<user>/<track or sets/...> URL, None for other links."""
    parsed = urlparse(url)
    host = parsed.netloc.lower().removeprefix("www.").removeprefix("m.")
    parts = [part for part in parsed.path.split("/") if part]
    if host != "soundcloud.com" or len(parts) < 2 or not all(re.fullmatch(r"[\w.-]+", part) for part in parts):
        return None
    return "https://soundcloud.com/" + "/".join(parts[:3])


def classify_url(url: str, title: str = "") -> dict | None:
    """A media item for links that need no lookup (embeddable video pages, SoundCloud, direct files), else None."""
    url = (url or "").strip()
    if not url.startswith(("http://", "https://")):
        return None
    found = video_provider(url)
    if found:
        return item(found[0], title, media_id=found[1], source_url=url)
    track = soundcloud_track(url)
    if track:
        return item("soundcloud", title or track.rsplit("/", 1)[-1].replace("-", " "), media_id=track, source_url=track)
    kind = media_kind(url)
    if kind:
        return item(kind, title or Path(urlparse(url).path).name, url=url)
    return None


def looks_like_feed(url: str) -> bool:
    path = urlparse(url).path.lower()
    return (path.endswith((".xml", ".rss", ".atom")) or "/feed" in path or "/rss" in path
            or "feeds." in urlparse(url).netloc.lower())


async def resolve_url(url: str, restricted: bool, title: str = "") -> MediaPick:
    """Media item(s) for any link the player understands; MediaError otherwise."""
    direct = classify_url(url, title)
    if direct:
        return MediaPick([direct])
    parsed = urlparse(url)
    host = parsed.netloc.lower().removeprefix("www.")
    if host == "archive.org" and parsed.path.startswith(("/details/", "/embed/")):
        identifier = parsed.path.split("/")[2]
        return await archive_item(identifier, restricted)
    if host == "podcasts.apple.com":
        match = re.search(r"/id(\d+)", parsed.path)
        if match:
            data = await get_json(ITUNES_LOOKUP_URL, restricted, {"id": match.group(1), "entity": "podcast"})
            feed = next((r.get("feedUrl") for r in data.get("results", []) if r.get("feedUrl")), None)
            if feed:
                return await podcast_episodes(feed, restricted)
        raise MediaError("Apple Podcasts page without a public feed")
    if looks_like_feed(url):
        return await podcast_episodes(url, restricted)
    raise MediaError("not a playable link: use a YouTube/Vimeo/Dailymotion/SoundCloud page, an archive.org item, a "
                     "podcast feed or a direct audio/video file (for web pages use show_to_user)")


# ---------------------------------------------------------------------------
# Searches
# ---------------------------------------------------------------------------

async def search_videos(query: str, language: str = "") -> MediaPick:
    """Video search (ddgs, YouTube page as a fallback): the embeddable results."""
    from engine.tools.web.web import search_with_fallback, search_youtube_directly

    results: list[dict] = []
    try:
        results = await asyncio.to_thread(search_with_fallback, query, "videos", MAX_RESULTS, language)
    except Exception:
        results = []
    items = [found for found in (classify_url(r.get("url", ""), r.get("title", "")) for r in results) if found]
    if not items:
        items = [found for found in (classify_url(r["url"], r["title"])
                                     for r in await search_youtube_directly(query, MAX_RESULTS)) if found]
    if not items:
        raise MediaError(f"no playable video found for '{query}'")
    return MediaPick(items[:1], [f"{entry['title']} - {entry['source_url']}" for entry in items[1:MAX_RESULTS]])


async def fetch_feed_document(url: str, restricted: bool) -> bytes:
    async with http_client(restricted) as client:
        async with client.stream("GET", url, headers=FEED_HEADERS) as response:
            if response.status_code >= 400:
                raise MediaError(f"the feed answered HTTP {response.status_code}")
            try:
                return await read_limited(response, MAX_FEED_BYTES)
            except DownloadTooLarge:
                raise MediaError("feed too large") from None


async def podcast_episodes(feed_url: str, restricted: bool) -> MediaPick:
    """The newest episode of a podcast feed (its enclosure); the next ones are listed for the model."""
    try:
        feed = await asyncio.to_thread(parse_feed, await fetch_feed_document(feed_url, restricted))
    except FeedError as exc:
        raise MediaError(str(exc)) from exc
    episodes = [entry for entry in feed.items if entry.enclosure.startswith(("http://", "https://"))]
    if not episodes:
        raise MediaError("the feed has no episodes with an audio/video file")
    items = []
    for entry in episodes[:MAX_RESULTS]:
        kind = "video" if entry.enclosure_type.startswith("video/") or media_kind(entry.enclosure) == "video" else "audio"
        items.append(item(kind, entry.title, url=entry.enclosure, source_url=entry.link or entry.enclosure,
                          subtitle=feed.title, duration=parse_duration(entry.duration)))
    others = [f"{entry['title']} ({entry['subtitle']}) - {entry['url']}" for entry in items[1:]]
    return MediaPick(items[:1], others, origin=f"podcast feed {feed_url}")


async def search_podcasts(query: str, restricted: bool) -> MediaPick:
    """iTunes Search API -> the best podcast's feed -> its newest episode; other podcasts are listed."""
    data = await get_json(ITUNES_SEARCH_URL, restricted,
                          {"term": query, "media": "podcast", "entity": "podcast", "limit": MAX_RESULTS})
    podcasts = [r for r in data.get("results", []) if str(r.get("feedUrl", "")).startswith(("http://", "https://"))]
    if not podcasts:
        raise MediaError(f"no podcast found for '{query}'")
    others = [f"podcast '{r.get('collectionName', '?')}' by {r.get('artistName', '?')} - feed {r['feedUrl']}"
              for r in podcasts[1:5]]
    last_error: MediaError | None = None
    for podcast in podcasts[:3]:                             # a broken feed: try the next match
        try:
            pick = await podcast_episodes(podcast["feedUrl"], restricted)
        except (MediaError, httpx.HTTPError, PermissionError) as exc:
            last_error = exc if isinstance(exc, MediaError) else MediaError(str(exc))
            continue
        for entry in pick.items:
            entry["subtitle"] = entry["subtitle"] or podcast.get("collectionName", "")
        pick.others = pick.others + others
        return pick
    raise last_error or MediaError(f"no podcast episode found for '{query}'")


def archive_files(identifier: str, metadata: dict) -> list[dict]:
    """Playable files of an archive.org item, in album order: MP3/OGG audio derivatives or MP4/WebM video."""
    files = [f for f in metadata.get("files", []) if isinstance(f, dict) and f.get("name")]
    mediatype = str(metadata.get("metadata", {}).get("mediatype", ""))
    album = str(metadata.get("metadata", {}).get("title", identifier))

    def track_key(entry: dict):
        number = re.match(r"\d+", str(entry.get("track", "")))
        return (int(number.group()) if number else 10 ** 6, entry["name"])

    def pick(extensions: tuple[str, ...], formats: tuple[str, ...] = ()) -> list[dict]:
        chosen = [f for f in files if str(f.get("format", "")) in formats] if formats else []
        return chosen or [f for f in files if f["name"].lower().endswith(extensions)]

    if mediatype == "movies":
        chosen = pick((".mp4",), ("h.264", "MPEG4", "512Kb MPEG4", "h.264 IA")) or pick((".webm", ".ogv"))
        kind = "video"
    else:
        chosen = pick((".mp3",), ("VBR MP3", "MP3", "128Kbps MP3", "64Kbps MP3")) or pick((".ogg", ".oga", ".flac"))
        kind = "audio"
    items = []
    for entry in sorted(chosen, key=track_key)[:MAX_TRACKS]:
        url = ARCHIVE_FILE_URL.format(identifier=identifier, name=quote(entry["name"]))
        items.append(item(kind, entry.get("title") or Path(entry["name"]).stem, url=url,
                          source_url=f"https://archive.org/details/{identifier}", subtitle=album,
                          duration=parse_duration(entry.get("length"))))
    return items


async def archive_item(identifier: str, restricted: bool) -> MediaPick:
    if not re.fullmatch(r"[\w.-]{1,100}", identifier or ""):
        raise MediaError("invalid archive.org identifier")
    metadata = await get_json(ARCHIVE_METADATA_URL.format(identifier=identifier), restricted)
    items = archive_files(identifier, metadata)
    if not items:
        raise MediaError(f"the archive.org item {identifier} has no playable audio/video file")
    return MediaPick(items, origin=f"archive.org item {identifier}")


async def search_archive(query: str, restricted: bool) -> MediaPick:
    """Internet Archive search in the audio and movies collections; the first item with playable files is used."""
    params = {"q": f"({query}) AND mediatype:(audio OR movies)", "fl[]": ["identifier", "title", "mediatype", "creator"],
              "rows": MAX_RESULTS, "output": "json", "sort[]": "downloads desc"}
    data = await get_json(ARCHIVE_SEARCH_URL, restricted, params)
    docs = [d for d in data.get("response", {}).get("docs", []) if d.get("identifier")]
    if not docs:
        raise MediaError(f"nothing found on the Internet Archive for '{query}'")
    for index, doc in enumerate(docs[:3]):
        try:
            pick = await archive_item(str(doc["identifier"]), restricted)
        except (MediaError, httpx.HTTPError, PermissionError):
            continue
        pick.others = [f"{d.get('title', d['identifier'])} ({d.get('mediatype', '?')}) - https://archive.org/details/{d['identifier']}"
                       for i, d in enumerate(docs) if i != index][:5]
        return pick
    raise MediaError(f"no playable item found on the Internet Archive for '{query}'")


# ---------------------------------------------------------------------------
# Local files
# ---------------------------------------------------------------------------

def local_media_files(path: Path) -> list[Path]:
    """The file itself, or the audio/video files directly inside a folder (sorted by name, at most MAX_TRACKS)."""
    if path.is_file():
        if not media_kind(path.name):
            raise MediaError(f"not an audio/video file: {path.name}")
        return [path]
    if path.is_dir():
        files = sorted((p for p in path.iterdir() if p.is_file() and media_kind(p.name) and not p.name.startswith(".")),
                       key=lambda p: p.name.lower())
        if not files:
            raise MediaError(f"no audio/video files in {path}")
        return files[:MAX_TRACKS]
    raise MediaError(f"file not found: {path}")


def local_items(raw_path: str, register) -> MediaPick:
    """Items for a local file or folder; register(path) -> file info of the chat (served by the engine)."""
    path = Path(os.path.realpath(os.path.expanduser(raw_path.strip())))
    items = []
    for file in local_media_files(path):
        info = register(file)
        items.append({**item(media_kind(file.name), file.stem, url=info["url"], source_url=str(file)),
                      "local": True, "file": info})
    return MediaPick(items, origin=f"local {'folder' if path.is_dir() else 'file'} {path}")
