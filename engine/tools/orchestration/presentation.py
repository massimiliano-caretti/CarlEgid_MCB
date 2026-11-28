"""
Tools to SHOW content to the user in the preview panel on the right of the
chat (the window splits: chat on the left, content on the right).

  - show_to_user  videos (embedded YouTube/Vimeo or video files), web pages
                  (embedded if the site allows it, otherwise a screenshot),
                  image galleries, result cards (e.g. listings with
                  photo, price and link), local files.
  - view_webpage  takes a picture of a page with the headless browser and has
                  the vision model look at it (useful for JavaScript sites)

Every preview is saved in the chat as an attachment of type "preview",
so it can still be reopened when the conversation is opened again later.
"""

from __future__ import annotations

import asyncio
import mimetypes
import os
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, quote_plus, unquote, urlparse

import httpx

from engine.core.i18n import msg
from engine.core.ids import new_id, safe_child
from engine.tools.framework.base import Tool, ToolContext, ToolResult, resolve_target, truncate
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.web.headless_browser import capture_page, capture_screenshot
from engine.tools.web.web import HTTP_HEADERS
from engine.core.service_views import ConversationStorage, MediaBackends, SettingsView

VIDEO_FILE_EXTENSIONS = (".mp4", ".webm", ".ogg", ".mov", ".m4v")
MAX_ITEMS = 30


# ---------------------------------------------------------------------------
# Recognition of embeddable videos
# ---------------------------------------------------------------------------

def video_provider(url: str) -> tuple[str, str] | None:
    """(provider, video id) of a YouTube/Vimeo/Dailymotion video page, otherwise None."""
    parsed = urlparse(url)
    host = parsed.netloc.lower().replace("www.", "").replace("m.", "")
    video_id = None
    if host in {"youtube.com", "music.youtube.com", "youtube-nocookie.com"}:
        if parsed.path == "/watch":
            video_id = parse_qs(parsed.query).get("v", [None])[0]
        elif parsed.path.startswith(("/shorts/", "/embed/", "/live/")):
            video_id = parsed.path.split("/")[2]
    elif host == "youtu.be":
        video_id = parsed.path.lstrip("/").split("/")[0]
    if video_id and re.fullmatch(r"[\w-]{6,20}", video_id):
        return "youtube", video_id
    if host == "vimeo.com" and re.fullmatch(r"/\d+", parsed.path):
        return "vimeo", parsed.path.lstrip("/")
    if host == "player.vimeo.com" and re.fullmatch(r"/video/\d+", parsed.path):
        return "vimeo", parsed.path.split("/")[2]
    if host in {"dailymotion.com", "dai.ly"}:
        parts = parsed.path.strip("/").split("/")
        candidate = parts[-1] if host == "dai.ly" else (parts[1] if parts[0] == "video" and len(parts) > 1 else
                                                        parts[2] if parts[:2] == ["embed", "video"] and len(parts) > 2 else "")
        candidate = candidate.split("_")[0]
        if re.fullmatch(r"[a-zA-Z0-9]{5,12}", candidate):
            return "dailymotion", candidate
    return None


def video_embed_url(url: str) -> str | None:
    """URL of the embeddable player for YouTube/Vimeo/Dailymotion, otherwise None."""
    found = video_provider(url)
    if not found:
        return None
    provider, video_id = found
    if provider == "youtube":
        return f"https://www.youtube-nocookie.com/embed/{video_id}?autoplay=1&rel=0"
    if provider == "vimeo":
        return f"https://player.vimeo.com/video/{video_id}"
    return f"https://www.dailymotion.com/embed/video/{video_id}"


MAPS_HOSTS = {"google.com", "maps.google.com"}
MAPS_QUERY_KEYS = ("q", "query", "destination", "daddr")


def maps_embed_url(url: str) -> str | None:
    """
    Google Maps' own embeddable page for a Maps link (a place, a search, a route's destination, coordinates); None for
    any other URL. Found live 2026-10-23: a Maps link cannot be framed (X-Frame-Options), so the side panel showed
    the headless browser's screenshot -- Google's cookie consent page -- instead of the map. The embed page (?q=...
    &output=embed) is framable, interactive and shows no consent page.
    """
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower().removeprefix("www.")
    if host not in MAPS_HOSTS or not (parsed.path.startswith("/maps") or host == "maps.google.com"):
        return None
    params = parse_qs(parsed.query)
    query = next((params[key][0] for key in MAPS_QUERY_KEYS if params.get(key) and params[key][0].strip()), "")
    if not query:
        parts = [unquote(part).replace("+", " ") for part in parsed.path.split("/") if part]
        kind = parts[1] if len(parts) > 1 and parts[0] == "maps" else ""
        named = [part for part in parts[2:] if not part.startswith(("@", "data="))]
        at = next((part for part in parts if part.startswith("@")), "")
        if kind in ("place", "search") and named:
            query = named[0]
        elif kind == "dir" and named:
            query = named[-1]                          # where the route goes
        elif at:
            query = ",".join(at[1:].split(",")[:2])    # "@lat,lon,zoom" -> "lat,lon"
    if not query.strip():
        return None
    return f"https://www.google.com/maps?q={quote_plus(query.strip())}&output=embed"


async def frame_allowed(url: str, restricted: bool = False) -> bool:
    """
    True if the site allows being shown in an iframe of another page (only the headers are read).
    restricted (users connected from the network): every request, redirects included, only towards public sites.
    """
    from engine.core.platform.network import public_only_hooks

    limits = {"event_hooks": public_only_hooks()} if restricted else {}
    try:
        async with httpx.AsyncClient(timeout=15, headers=HTTP_HEADERS, follow_redirects=True, **limits) as client:
            async with client.stream("GET", url) as response:
                pass
    except (httpx.HTTPError, PermissionError):
        return False
    frame_options = response.headers.get("x-frame-options", "").lower()
    policy = response.headers.get("content-security-policy", "").lower()
    if frame_options in {"deny", "sameorigin"}:
        return False
    match = re.search(r"frame-ancestors([^;]*)", policy)
    if match and "*" not in match.group(1):
        return False
    return True


# ---------------------------------------------------------------------------
# Automatic preview (safety net if the model forgets show_to_user)
# ---------------------------------------------------------------------------

# Multilingual user-input data: words (Italian and English) with which the user asks to SEE something
SHOW_REQUEST_PATTERN = re.compile(
    r"\b(fammel[oaie] vedere|fammi vedere|mostra(mi|melo|mela|meli)?|fai vedere|guarda(re)?|vedere|apri(mi)?|riproduci|"
    r"show( me)?|let me see|see|watch|look at|display|open|play)\b",
    re.IGNORECASE,
)
URL_PATTERN = re.compile(r"https?://[^\s)\]>\"']+")


def automatic_preview(user_text: str, assistant_text: str, tool_outputs: list[str] | None = None) -> dict | None:
    """
    If the user asked to SEE something, returns the preview of the first embeddable video
    mentioned in the answer or, failing that, found by the tools during this turn.
    """
    if not SHOW_REQUEST_PATTERN.search(user_text or ""):
        return None
    candidates = URL_PATTERN.findall(assistant_text or "")
    for output in tool_outputs or []:
        candidates += URL_PATTERN.findall(output)
    for url in candidates:
        embed = video_embed_url(url.rstrip(".,;:"))
        if embed:
            return {"id": new_id(), "kind": "preview", "preview_kind": "video_embed", "embed_url": embed,
                    "source_url": url, "name": "Video", "title": "Video"}
    return None


# ---------------------------------------------------------------------------
# Local files named by an item (image, url): served to the panel through /api/files/<id>
# ---------------------------------------------------------------------------

SERVED_PREFIXES = ("http://", "https://", "/api/")      # what the panel shows as it is (preview_renderer.js absolute)
OTHER_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]+:")    # data:, javascript:... (two letters at least: not C:\)


def local_reference(raw: str, context: ToolContext) -> list[Path] | None:
    """
    The candidate files a reference names (a plain path, a file:// URL, a %-encoded path: the model copies paths in
    every form), most likely first; None for an address the panel shows as it is (http/https, /api/...), [] for any
    other scheme (data:, javascript:...), which the panel never shows.
    """
    text = raw.strip()
    if text.startswith(SERVED_PREFIXES):
        return None
    if text.lower().startswith("file://"):
        texts = [unquote(urlparse(text).path)]
    elif OTHER_SCHEME.match(text):
        return []
    else:
        texts = [text, unquote(text)] if "%" in text else [text]
    bases = dict.fromkeys([context.code_root, context.workspace])      # relative: the project, then the chat's folder
    found = [resolve_target(t, base) for t in texts for base in bases]
    if not any(path.exists() for path in found):     # "<chat id typo>  /outputs/x.png" (path_repair, read tools' rules)
        from engine.tools.framework.path_repair import repair_candidate, repair_enabled
        if repair_enabled(context):
            found += [fixed for t in texts for base in bases if (fixed := repair_candidate(t, base, context))]
    return list(dict.fromkeys(found))


def shown_file_roots(context: ToolContext) -> list[Path]:
    """
    Where a shown local file may live: the folders a turn works in freely (the chat's working folder, the open
    project, the /add-dir folders: impact.zone_for) and the chat's attachments.
    """
    from engine.security.permissions.impact import zone_for

    from engine.storage.temporary_chat.registry import chat_folder

    services: SettingsView = context.services
    files_dir = services.settings.paths.files_dir
    attachments = [chat_folder(files_dir, context.conversation_id, "files"),   # its home's media (or temporary)
                   safe_child(files_dir, context.conversation_id)]              # the place of before
    return [*zone_for(context).writable_roots, *dict.fromkeys(Path(os.path.realpath(folder)) for folder in attachments)]


def near_name(path: Path) -> Path | None:
    """
    The one file of the same folder whose name differs only by the "_" a generator appends or by its case (live
    2026-10-24: "image_00030.png" for ComfyUI's "image_00030_.png"); None when there is none or more than one.
    """
    def key(name: str) -> str:
        stem, dot, ext = name.lower().rpartition(".")
        return f"{(stem or ext).rstrip('_')}{dot}{ext if stem else ''}"

    try:
        found = [p for p in path.parent.iterdir() if p.is_file() and key(p.name) == key(path.name)]
    except OSError:
        return None
    return found[0] if len(found) == 1 else None


def chosen_file(candidates: list[Path]) -> Path:
    """The first candidate that exists, else one whose name is nearly the same, else the most likely one (the error)."""
    return next((p for p in candidates if p.is_file()), None) or next(
        (near for p in candidates if (near := near_name(p)) is not None), candidates[0])


def served_file(candidates: list[Path], context: ToolContext) -> tuple[dict | None, str]:
    """
    (the chat file's info, "") for the first existing candidate inside shown_file_roots(), registered in the chat's
    files (served at its /api/files/<id> URL); (None, why it cannot be shown) when it is outside them or missing.
    """
    if not candidates:
        return None, "not a web address or a local file"
    path = chosen_file(candidates)
    if not any(path == root or path.is_relative_to(root) for root in shown_file_roots(context)):
        return None, f"{path} is outside the chat's working folder, the open project and the attachments"
    if not path.is_file():
        return None, f"file not found: {path}"
    services: ConversationStorage = context.services
    return services.files.register(context.conversation_id, path, origin="generated"), ""


def served_url(raw: str, context: ToolContext) -> tuple[str, str]:
    """(address for the panel, "") or ("", why it cannot be shown): a web or /api/ address as it is, a local file served."""
    candidates = local_reference(raw, context)
    if candidates is None:
        return raw.strip(), ""
    info, problem = served_file(candidates, context)
    return (info["url"] if info else ""), problem


def names_local_file(raw: str, context: ToolContext) -> bool:
    """A card's link that names a local file (a path written as one, or one that exists); a bare site name is not."""
    candidates = local_reference(raw, context)
    return bool(candidates) and (raw.strip().startswith(("/", "~", "file:")) or chosen_file(candidates).is_file())


def not_shown_note(problems: list[str]) -> str:
    """The part of the result naming what the user did NOT see, so the model never claims it was shown."""
    if not problems:
        return ""
    return "NOT shown to the user (say so, do not claim it was seen): " + "; ".join(problems)


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

IMAGE_KEYS = ("url", "image", "path", "file")             # where an images item names its picture
NO_IMAGES = ('no images: kind "images" needs items=[{"url": "<a local file path or a web address>", '
             '"caption": "..."}] (or url / path with one image)')

class ShowToUserTool(Tool):
    name = "show_to_user"
    path_scope = "file_read"
    paths_from_process_cwd = True
    group = "presentation"
    description = (
        "SHOWS the user a video, webpage, images, cards (no image: full text) or a local file in the side panel."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "kind": {"type": "string", "enum": ["video", "webpage", "images", "cards", "file"], "description": "Kind"},
            "title": {"type": "string", "description": "Title"},
            "url": {"type": "string", "description": "URL"},
            "path": {"type": "string", "description": "Path"},
            "items": {"type": "array", "description": "Max 30",
                      "items": {"type": "object", "properties": {
                          "url": {"type": "string", "description": "URL"},
                          "caption": {"type": "string", "description": "Caption"},
                          "title": {"type": "string", "description": "Title"},
                          "image": {"type": "string", "description": "URL/path"},
                          "price": {"type": ["string", "number"], "description": "Price"},
                          "description": {"type": "string", "description": "Text"},
                          "source": {"type": "string", "description": "Site"}}}},
        },
        "required": ["kind"],
    }
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=True)

    def target_paths(self, arguments: dict, context: ToolContext) -> list[Path]:
        """`path`, plus the local files named by `url` and the items' url / image: the path rules judge them too."""
        paths = super().target_paths(arguments, context)
        items = [i for i in (arguments.get("items") or []) if isinstance(i, dict)] if isinstance(arguments.get("items"), list) else []
        for raw in [arguments.get("url"), *(item.get(key) for item in items for key in IMAGE_KEYS)]:
            candidates = local_reference(raw, context) if isinstance(raw, str) and raw.strip() else None
            if candidates:
                path = chosen_file(candidates)
                if path not in paths:
                    paths.append(path)
        return paths

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        kind = arguments.get("kind")
        title = str(arguments.get("title") or "").strip()
        builders = {"video": self._video, "webpage": self._webpage, "images": self._images, "cards": self._cards, "file": self._file}
        if kind not in builders:
            return ToolResult.failure("invalid kind")
        preview, files, note = await builders[kind](arguments, context)
        if preview is None:
            return ToolResult.failure(note)
        preview.update({"id": new_id(), "kind": "preview", "preview_kind": preview.get("preview_kind", kind),
                        "name": title or preview.get("name") or kind, "title": title or preview.get("name") or kind})
        return ToolResult(f"Shown to the user in the panel on the right: {preview['title']}. {note}".strip(), files=files, preview=preview)

    # ------------------------------------------------------------ kinds of content
    async def _video(self, arguments, context):
        url = str(arguments.get("url") or "").strip()
        if not url:
            return None, [], "missing url"
        embed = video_embed_url(url)
        # "media": the item for the player panel of the interface (engine/tools/media/player.py), which
        # plays videos next to the chat and keeps them playing across messages and chat switches
        if embed:
            provider, video_id = video_provider(url)
            return {"preview_kind": "video_embed", "embed_url": embed, "source_url": url,
                    "media": {"provider": provider, "media_id": video_id, "source_url": url}}, [], ""
        candidates = local_reference(url, context)
        if candidates is not None:                               # a video file on disk: shown as a chat file
            info, problem = served_file(candidates, context)
            if problem:
                return None, [], f"video not shown: {problem}"
            return {"preview_kind": "file", "file": info, "name": info["name"]}, [], ""
        if urlparse(url).path.lower().endswith(VIDEO_FILE_EXTENSIONS):
            return {"preview_kind": "video_file", "video_url": url, "source_url": url,
                    "media": {"provider": "video", "url": url, "source_url": url}}, [], ""
        return await self._webpage({"url": url}, context)

    async def _webpage(self, arguments, context):
        url = str(arguments.get("url") or "").strip()
        if not url.startswith(("http://", "https://")):
            return None, [], "invalid url"
        if video_embed_url(url):
            return await self._video({"url": url}, context)
        maps = maps_embed_url(url)
        if maps:                                       # the live, interactive map: no screenshot, no consent page
            return {"preview_kind": "webpage", "source_url": maps, "embeddable": True, "screenshot_url": None}, [], ""
        await context.status(msg("Preparing the preview of {url}", url=url))
        embeddable = await frame_allowed(url, context.restricted)
        files: list[Path] = []
        screenshot_url = None
        if context.restricted:
            # Users connected from the network: no screenshot. The engine's browser follows redirects and DNS
            # changes that a check of the first URL cannot see (the engine itself, the LAN); the iframe is loaded by
            # the user's own browser instead.
            if not embeddable:
                return {"preview_kind": "link", "source_url": url}, [], "The site cannot be embedded: showing the link."
            return {"preview_kind": "webpage", "source_url": url, "embeddable": True, "screenshot_url": None}, files, ""
        try:
            from engine.tools.media.subtitles import unique_output
            target = unique_output(context.workspace / "outputs", f"page_{datetime.now():%Y%m%d_%H%M%S}", ".png")
            shot = await capture_screenshot(url, target)                   # never over an earlier screenshot
            services: ConversationStorage = context.services
            info = services.files.register(context.conversation_id, shot, origin="generated")
            screenshot_url = info["url"]
            files.append(shot)
        except RuntimeError:
            if not embeddable:
                return {"preview_kind": "link", "source_url": url}, [], "The site can be neither embedded nor captured: showing the link."
        note = "" if embeddable else "The site does not allow embedding: showing a screenshot with the link."
        return {"preview_kind": "webpage", "source_url": url, "embeddable": embeddable, "screenshot_url": screenshot_url}, files, note

    async def _images(self, arguments, context):
        # An item's file under another key (live 2026-11-25: {"caption", "description", "image": <path>} failed twice,
        # then the same-failure guard): "image", "path" and "file" count as its url
        items = [{**i, "url": next(str(i[key]) for key in IMAGE_KEYS if str(i.get(key) or "").strip())}
                 for i in (arguments.get("items") or [])
                 if isinstance(i, dict) and any(str(i.get(key) or "").strip() for key in IMAGE_KEYS)][:MAX_ITEMS]
        one = str(arguments.get("url") or arguments.get("path") or "").strip()
        if not items and one:                         # one image given as url / path (live 2026-10-24, three times)
            items = [{"url": one, "caption": str(arguments.get("title") or "")}]
        if not items:
            return None, [], NO_IMAGES
        shown, problems = [], []
        for number, item in enumerate(items, 1):
            local = local_reference(str(item["url"]), context)
            path = chosen_file(local) if local else None
            if path is not None and path.is_file() and not (mimetypes.guess_type(path.name)[0] or "").startswith("image/"):
                if len(items) == 1:                   # live 2026-10-24: her poem (.txt) drawn as a broken image
                    return await self._file({"path": str(path)}, context)
                problems.append(f"item {number}: {path.name} is not an image (show it with kind=file)")
                continue
            url, problem = served_url(str(item["url"]), context)
            if problem:
                problems.append(f"item {number}: image not shown: {problem}")
            else:
                shown.append({"url": url, "caption": item.get("caption", "")})
        if not shown:
            return None, [], "; ".join(problems)
        return {"preview_kind": "images", "items": shown}, [], not_shown_note(problems)

    async def _cards(self, arguments, context):
        items = [i for i in (arguments.get("items") or []) if isinstance(i, dict) and (i.get("title") or i.get("url"))][:MAX_ITEMS]
        if not items:
            return None, [], "no results (items=[{title, url, image, price, description, source}])"
        keys = ("title", "url", "image", "price", "description", "source")
        cards, problems = [], []
        for number, item in enumerate(items, 1):
            card = {k: str(item.get(k) or "") for k in keys}
            if card["image"].strip():                    # a local file becomes its /api/ address; else the card is left out
                card["image"], problem = served_url(card["image"], context)
                if problem:
                    problems.append(f"item {number}: image not shown: {problem}")
                    continue
            if card["url"].strip() and names_local_file(card["url"], context):
                card["url"], problem = served_url(card["url"], context)
                if problem:                              # the card is shown, without its link
                    problems.append(f"item {number}: link not shown: {problem}")
            cards.append(card)
        if not cards:
            return None, [], "; ".join(problems)
        return {"preview_kind": "cards", "items": cards}, [], not_shown_note(problems)

    async def _file(self, arguments, context):
        # the path may come as `url` too, relative to the project or the chat's folder (live 2026-10-24: the model
        # put the image's path in url four times; an empty path resolved to the engine's own folder)
        raw = str(arguments.get("path") or arguments.get("url") or "").strip()
        candidates = local_reference(os.path.expanduser(raw), context) if raw else []
        if not candidates:
            return None, [], "no file (path= the file's path)" if not raw else f"not a local file: {raw}"
        path = chosen_file(candidates)                 # the path rules judged it (target_paths), as before
        if not path.is_file():
            return None, [], f"file not found: {path}"
        services: ConversationStorage = context.services
        info = services.files.register(context.conversation_id, path, origin="generated")
        return {"preview_kind": "file", "file": info, "name": path.name}, [], ""


class ViewWebpageTool(Tool):
    name = "view_webpage"
    group = "web"
    description = (
        "Opens a web page in a headless browser (JavaScript sites render), and the vision model answers the "
        "question from a screenshot. When fetch_webpage gets no content."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "url": {"type": "string", "description": "URL"},
            "question": {"type": "string", "description": "What to look for"},
        },
        "required": ["url"],
    }
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=True)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        url = str(arguments.get("url") or "").strip()
        if not url.startswith(("http://", "https://")):
            return ToolResult.failure("invalid url")
        if context.restricted:
            # The headless browser follows redirects / DNS rebinding to the engine or the LAN unchecked
            return ToolResult.failure("view_webpage is not available to users connected from the network: use "
                                      "fetch_webpage (public sites only)")
        await context.status(msg("Opening {url} in the browser", url=url))
        try:
            shot, html = await capture_page(url, context.workspace / "downloads" / f"view_{datetime.now():%Y%m%d_%H%M%S}.png")
        except RuntimeError as exc:                          # no browser installed, timeout, failed screenshot
            return ToolResult.failure(f"the page could not be opened in the browser: {exc}; try fetch_webpage")
        question = arguments.get("question") or "Describe the main content of the page, with all the important data (texts, prices, dates)."
        await context.status(msg("Looking at the page with the vision model"))
        services: MediaBackends = context.services
        answer = await services.vision.describe_path(shot, question)
        output = f"Screenshot: {shot}\nObservation:\n{answer}"
        if html.strip():
            # Text of the rendered page: saved whole in the files of the chat, the model gets a preview and the path
            output += "\n\nTEXT OF THE PAGE:\n" + await asyncio.to_thread(rendered_page_output, html, url, context)
        return ToolResult(truncate(output, services.settings.agent.max_tool_output_chars))


def rendered_page_output(html: str, url: str, context: ToolContext) -> str:
    """Readable text of a rendered page saved as Markdown in the chat files; returns the preview for the model."""
    from engine.tools.web.web import ReadableTextParser, page_markdown, saved_page_output

    parser = ReadableTextParser(url)
    parser.feed(html[:4 * 1024 ** 2])
    return saved_page_output(context.services, context.conversation_id, url,
                             page_markdown(url, parser.title, parser.text(), parser.links))
