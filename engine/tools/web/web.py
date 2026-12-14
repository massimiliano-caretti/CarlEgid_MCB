"""
Internet tools: search, page reading, file download.

  - web_search        text/news/image search with the ddgs library (several engines
                      with automatic fallback); fallback: DuckDuckGo HTML
  - fetch_webpage     downloads a page: title, readable text, links, images and iframes.
                      The full text is saved as Markdown in the files of the chat; the model
                      gets a preview plus the path to read the rest with read_file
  - download_file     saves a file from a URL into the downloads folder of the chat
  - look_at_image_url downloads an image from the web and has the vision model look at it
                      (e.g. "look at the Monte Cimone webcam: is there snow?")
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, unquote, urljoin, urlparse

import httpx

from engine.core.i18n import msg
from engine.core.platform.bounded_download import DownloadStatusError, DownloadTooLarge, download_to_file, read_truncated
from engine.core.platform.network import public_only_hooks
from engine.storage.file_store import safe_filename
from engine.storage.output_names import free_sibling
from engine.tools.framework.base import Tool, ToolContext, ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.web import page_question, page_reading
from engine.core.service_views import ChatWorkspace, ConversationStorage, MediaBackends, SettingsView

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/126.0 Safari/537.36"
)
HTTP_HEADERS = {"User-Agent": USER_AGENT, "Accept-Language": "it-IT,it;q=0.9,en;q=0.8"}
SEARCH_URL = "https://html.duckduckgo.com/html/"
MAX_DOWNLOAD_BYTES = 2 * 1024 ** 3
MAX_PAGE_BYTES = 4 * 1024 ** 2          # pages over 4 MB are truncated before parsing
# The whole download of a page or an image, connection to last byte. httpx's timeout bounds each read only, so a
# server that sends a little now and then held a turn for good (live 2026-12-14: a public statistics site kept
# fetch_webpage reading for over 7 minutes, and the turns after it waited behind that turn)
PAGE_DEADLINE_S = 90.0
MAX_IMAGE_BYTES = 40 * 1024 ** 2        # look_at_image_url: bigger "images" are refused while downloading
# Pages saved to file: the model sees only the first lines (it reads the rest with read_file)
PAGE_PREVIEW_LINES = 100
PAGE_PREVIEW_BYTES = 8 * 1024
# Engines tried in order by ddgs (blocked ones are skipped)
SEARCH_BACKENDS = "auto"                                   # ddgs picks the backends that work now (names change across versions)
SEARCH_REGION = "wt-wt"                                    # no region bias (fallback)
# ddgs region of each interface language: "wt-wt" alone made the auto backends query nonexistent hosts (wt.wikipedia.org)
REGION_BY_LANGUAGE = {"en": "us-en", "it": "it-it", "fr": "fr-fr", "es": "es-es", "de": "de-de", "pt": "pt-pt",
                      "ru": "ru-ru", "zh": "cn-zh", "ja": "jp-jp", "nl": "nl-nl", "ko": "kr-kr", "pl": "pl-pl",
                      "sv": "se-sv", "el": "gr-el", "ro": "ro-ro", "cs": "cz-cs", "hu": "hu-hu", "uk": "ua-uk"}


def search_region(language: str | None) -> str:
    return REGION_BY_LANGUAGE.get((language or "").split("-")[0].lower(), "us-en")


def search_with_fallback(query: str, kind: str, limit: int, language: str | None) -> list[dict]:
    """ddgs backends fail now and then for a region: the language's region first, then us-en."""
    last_error: Exception | None = None
    for region in dict.fromkeys((search_region(language), "us-en")):
        try:
            results = search_with_ddgs(query, kind, limit, region)
        except Exception as exc:
            last_error = exc
            continue
        if results:
            return results
    if last_error is not None:
        raise last_error
    return []
IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp")
SEARCH_KINDS = ("text", "news", "images", "videos")

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# HTML parsers (standard library only)
# ---------------------------------------------------------------------------

class ReadableTextParser(HTMLParser):
    """Extracts readable text, title and links, ignoring scripts, styles and menus."""

    SKIP_TAGS = {"script", "style", "noscript", "svg", "nav", "footer", "header", "form", "iframe"}
    BLOCK_TAGS = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section", "article", "pre", "blockquote"}

    def __init__(self, base_url: str):
        super().__init__(convert_charrefs=True)
        self._base_url = base_url
        self._skip_depth = 0
        self._in_title = False
        self.title = ""
        self.parts: list[str] = []
        self.links: list[tuple[str, str]] = []
        self.images: list[tuple[str, str]] = []       # (alt text, url)
        self.iframes: list[str] = []
        self._current_link: str | None = None
        self._link_text: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in {"iframe", "video", "source"}:
            src = dict(attrs).get("src")                 # before the skip check: iframes are skipped as text
            if src:
                self.iframes.append(urljoin(self._base_url, src))
        if tag in self.SKIP_TAGS:
            self._skip_depth += 1
        elif tag == "title":
            self._in_title = not self._skip_depth and not self.title   # not the <title> of an inline <svg>
        elif tag == "img":
            attributes = dict(attrs)
            src = attributes.get("src") or attributes.get("data-src")
            if src and not src.startswith("data:"):
                self.images.append((attributes.get("alt") or "", urljoin(self._base_url, src)))
        elif tag == "a":
            href = dict(attrs).get("href")
            if href and not href.startswith(("javascript:", "#", "mailto:")):
                self._current_link = urljoin(self._base_url, href)
                self._link_text = []
        if tag in self.BLOCK_TAGS:
            self.parts.append("\n")
        if tag in {"h1", "h2", "h3"}:
            self.parts.append("## ")

    def handle_endtag(self, tag):
        if tag in self.SKIP_TAGS and self._skip_depth:
            self._skip_depth -= 1
        elif tag == "title":
            self._in_title = False
        elif tag == "a" and self._current_link:
            text = " ".join("".join(self._link_text).split())
            if text:
                self.links.append((text, self._current_link))
            self._current_link = None

    def handle_data(self, data):
        if self._in_title:
            self.title += data
            return
        if self._skip_depth:
            return
        self.parts.append(data)
        if self._current_link is not None:
            self._link_text.append(data)

    def text(self) -> str:
        raw = "".join(self.parts)
        lines = [" ".join(line.split()) for line in raw.splitlines()]
        return re.sub(r"\n{3,}", "\n\n", "\n".join(line for line in lines if line))


class DuckDuckGoResultParser(HTMLParser):
    """Extracts title, URL and snippet from the results page of html.duckduckgo.com."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.results: list[dict] = []
        self._field: str | None = None

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        css = attributes.get("class") or ""
        if tag == "a" and "result__a" in css:
            self.results.append({"title": "", "url": self._clean_url(attributes.get("href", "")), "snippet": ""})
            self._field = "title"
        elif "result__snippet" in css and self.results:
            self._field = "snippet"

    def handle_endtag(self, tag):
        if tag in {"a", "td", "div"}:
            self._field = None

    def handle_data(self, data):
        if self._field and self.results:
            self.results[-1][self._field] += data

    @staticmethod
    def _clean_url(href: str) -> str:
        """DuckDuckGo wraps links in /l/?uddg=<real url>."""
        if "uddg=" in href:
            return unquote(parse_qs(urlparse(href).query).get("uddg", [href])[0])
        return href if href.startswith("http") else urljoin("https://duckduckgo.com", href)


# ---------------------------------------------------------------------------
# Pages saved to file (fetch_webpage, view_webpage, deep_research)
# ---------------------------------------------------------------------------

def page_markdown(url: str, title: str, text: str, links: list[tuple[str, str]] | None = None) -> str:
    """Full extracted page as a Markdown document (title, source, text, links)."""
    document = f"# {' '.join(title.split()) or url}\n\nSource: {url}\nRetrieved: {datetime.now():%Y-%m-%d %H:%M}\n\n{text.strip()}\n"
    if links:
        document += "\n## Links\n" + "\n".join(f"- [{' '.join(label.split())[:120]}]({href})" for label, href in links[:300]) + "\n"
    return document


def page_file_name(url: str) -> str:
    """Readable file name for a saved page: web_<site>_<path>.md."""
    parsed = urlparse(url)
    slug = re.sub(r"[^\w]+", "_", f"{parsed.netloc}_{parsed.path}".lower()).strip("_")[:70] or "page"
    return safe_filename(f"web_{slug}.md")


def save_page_markdown(services: ChatWorkspace, conversation_id: str, url: str, markdown: str) -> Path | None:
    """
    Saves the full page in the files area of the chat (data/files/<chat>/, registered in the files table:
    it belongs to the chat and to its owner like an attachment) and marks it as external content, so that
    reading it later with read_file is treated as untrusted. None when it cannot be saved.
    """
    files = getattr(services, "files", None)
    if files is None or not conversation_id:
        return None
    try:
        info = files.save_bytes(conversation_id, page_file_name(url), markdown.encode("utf-8"), origin="web")
    except Exception as exc:                          # saving is a help: the preview still reaches the model
        logger.warning("Web page not saved to file: %s", exc)
        return None
    path = Path(info["path"])
    guard_store = getattr(services, "guard", None)
    if guard_store is not None and hasattr(guard_store, "for_conversation"):
        guard = guard_store.for_conversation(conversation_id)
        if hasattr(guard, "register_external_path"):
            guard.register_external_path(path)
    return path


def page_preview(markdown: str, max_lines: int = PAGE_PREVIEW_LINES, max_bytes: int = PAGE_PREVIEW_BYTES) -> tuple[str, int, bool]:
    """First lines of the page (at most max_lines and max_bytes). Returns (preview, total lines, truncated)."""
    lines = markdown.splitlines()
    kept, size = [], 0
    for line in lines[:max_lines]:
        size += len(line.encode("utf-8")) + 1
        if size > max_bytes:
            break
        kept.append(line)
    truncated = len(kept) < len(lines)
    if not kept and lines:                            # a single huge line: cut it
        kept = [lines[0].encode("utf-8")[:max_bytes].decode("utf-8", errors="ignore")]
    return "\n".join(kept), len(lines), truncated


def saved_page_output(services: ChatWorkspace, conversation_id: str, url: str, markdown: str, header: str = "") -> str:
    """
    What the model receives for a page: the header, a preview of the saved Markdown and, when the page is
    longer, the path of the full file and how to continue reading it with read_file(start_line=...).
    """
    preview, total, truncated = page_preview(markdown)
    path = save_page_markdown(services, conversation_id, url, markdown)
    if focused := page_reading.excerpt(markdown):        # a reader that wants the lines about the request only
        return f"{header}{focused}\n\n[Lines about the request, of {total}" + (f"; full page: {path}]" if path else "]")
    output = f"{header}{preview}"
    shown = len(preview.splitlines())
    if truncated and path:
        output += (f"\n\n[Preview: lines 1-{shown} of {total}. Full page saved to {path} - read the rest with "
                   f"read_file(path=\"{path}\", start_line={shown + 1})]")
    elif truncated:
        output += f"\n\n[Preview: lines 1-{shown} of {total}; the rest of the page was omitted]"
    elif path:
        output += f"\n\n[Whole page shown ({total} lines); also saved to {path}]"
    return output


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

free_path = free_sibling              # `path`, or <stem>_2, <stem>_3...: a download never replaces an earlier file


def network_limits(context: ToolContext) -> dict:
    """
    Every request of the agent's web tools (redirects included) is checked before it leaves. Users connected from the
    network: public sites only. The owner: any site, the home network included, but never CarlEgid's own engine /
    interface ports on this computer (a request from this computer acts with the owner's powers, so a page or a
    prompt-injected URL must not drive CarlEgid's API) nor link-local addresses (cloud metadata services);
    engine/security/guards/url_guard.py.
    """
    if context.restricted:
        return {"event_hooks": public_only_hooks()}
    from engine.security.guards.url_guard import guard_hooks, url_problem

    async def owner_problem(url: str) -> str | None:
        return await url_problem(url, allow_private=True)
    return {"event_hooks": guard_hooks(owner_problem)}


def search_with_ddgs(query: str, kind: str, limit: int, region: str = "us-en") -> list[dict]:
    """Synchronous search with ddgs (run in a thread). Returns uniform dictionaries."""
    from ddgs import DDGS

    client = DDGS(timeout=20)
    if kind == "news":
        raw = client.news(query, region=region, max_results=limit)
        return [{"title": r.get("title", ""), "url": r.get("url", ""), "snippet": f"{r.get('date', '')} {r.get('source', '')} - {r.get('body', '')}"} for r in raw]
    if kind == "videos":
        raw = client.videos(query, region=region, max_results=limit)
        return [{"title": r.get("title", ""), "url": r.get("content", ""),
                 "snippet": f"{r.get('publisher', '')} · duration {r.get('duration', '?')} · {r.get('published', '')[:10]} - {r.get('description', '')}"}
                for r in raw]
    if kind == "images":
        raw = client.images(query, region=region, max_results=limit)
        return [{"title": r.get("title", ""), "url": r.get("image", ""), "snippet": f"page: {r.get('url', '')} ({r.get('width')}x{r.get('height')})"} for r in raw]
    raw = client.text(query, region=region, max_results=limit, backend=SEARCH_BACKENDS)
    return [{"title": r.get("title", ""), "url": r.get("href", ""), "snippet": r.get("body", "")} for r in raw]


YOUTUBE_RESULT_PATTERN = re.compile(
    r'"videoRenderer":\{"videoId":"([\w-]{11})".*?"title":\{"runs":\[\{"text":"((?:[^"\\]|\\.)*)"\}.*?'
    r'(?:"lengthText":\{"accessibility":\{"accessibilityData":\{"label":"([^"]*)")?',
    re.DOTALL,
)


async def search_youtube_directly(query: str, limit: int) -> list[dict]:
    """Fallback for videos: reads the results from the YouTube search page."""
    async with httpx.AsyncClient(timeout=30, headers=HTTP_HEADERS, follow_redirects=True) as client:
        response = await client.get("https://www.youtube.com/results", params={"search_query": query, "hl": "it"})
    results, seen = [], set()
    for video_id, title, length in YOUTUBE_RESULT_PATTERN.findall(response.text):
        if video_id in seen:
            continue
        seen.add(video_id)
        clean_title = title.encode().decode("unicode_escape", errors="ignore").encode("latin-1", errors="ignore").decode("utf-8", errors="ignore")
        results.append({"title": clean_title or title, "url": f"https://www.youtube.com/watch?v={video_id}",
                        "snippet": f"YouTube · duration {length or '?'}"})
        if len(results) >= limit:
            break
    return results


async def search_with_duckduckgo_html(query: str, limit: int) -> list[dict]:
    """Dependency-free fallback: DuckDuckGo HTML page."""
    async with httpx.AsyncClient(timeout=30, headers=HTTP_HEADERS, follow_redirects=True) as client:
        response = await client.post(SEARCH_URL, data={"q": query, "kl": SEARCH_REGION})
    parser = DuckDuckGoResultParser()
    parser.feed(response.text)
    return [r for r in parser.results if r["url"].startswith("http")][:limit]


class WebSearchTool(Tool):
    name = "web_search"
    read_only = True
    group = "web"
    description = (
        "Searches the web (Parallel Search, ddgs, DuckDuckGo / YouTube) and returns numbered results (title, URL, "
        "excerpt) to cite as [n]: web pages, news, images (direct URLs) or videos. Use it for up-to-date information, "
        "documentation, files, webcams; then read the sources with fetch_webpage. Network access."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "Search text"},
            "kind": {"type": "string", "default": "text", "description": f"{', '.join(SEARCH_KINDS)}; others: text"},
            "max_results": {"type": "integer", "default": 8, "description": "Results, clamped 1-25"},
        },
        "required": ["query"],
    }
    annotations = ToolAnnotations(open_world_hint=True)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        query = str(arguments.get("query", "")).strip()
        if not query:
            return ToolResult.failure("empty query")
        kind = str(arguments.get("kind") or "text").strip().lower()
        if kind not in SEARCH_KINDS:
            kind = "text"
        limit = max(1, min(int(arguments.get("max_results") or 8), 25))
        await context.status(msg("Searching the web: {query}", query=query))
        results: list[dict] = []
        if kind == "text":                                  # MCP-W: the free Parallel Search first (parallel_search.py)
            from engine.tools.web import parallel_search
            results = await parallel_search.results(context.services, query, limit, context.conversation_id,
                                                    getattr(context, "model_name", "") or "") or []
        try:
            results = results or await asyncio.to_thread(search_with_fallback, query, kind, limit, context.language)
        except Exception as exc:
            logger.info("ddgs returned no results (%s), trying DuckDuckGo HTML", exc)
        header = ""
        if not results and kind == "news":
            # The news engines of ddgs often find nothing for local, non-English queries: the web results of the
            # same query (local newspapers' pages) answer the question better than an error
            try:
                results = await asyncio.to_thread(search_with_fallback, query, "text", limit, context.language)
            except Exception as exc:
                logger.info("ddgs text search for a news query returned nothing (%s)", exc)
            if results:
                header = "(No news-engine results: web results for the same query; check the dates on the pages.)\n"
        if not results and kind in ("text", "news"):
            results = await search_with_duckduckgo_html(query, limit)
        if not results and kind == "videos":
            results = await search_youtube_directly(query, limit)
        if not results:
            return ToolResult.failure("no results: rephrase the query (different keywords, in English or in Italian)")
        # Every result has a source number that is stable within the turn: the model uses it to cite ([n])
        services: ConversationStorage = context.services
        sources = services.sources.for_conversation(context.conversation_id)
        from engine.tools.web.parallel_search import EXCERPT_CHARS
        snippet_chars = EXCERPT_CHARS if any(len(r.get("snippet") or "") > 300 for r in results) else 300
        lines = [
            f"[{sources.register(r['url'], r['title'])}] {' '.join(r['title'].split())}\n   {r['url']}\n   {' '.join(r['snippet'].split())[:snippet_chars]}"
            for r in results
        ]
        return ToolResult(header + "\n".join(lines))


async def read_capped(response: httpx.Response, cap: int) -> tuple[bytes, bool]:
    """
    Body of a streamed response, at most `cap` bytes: (data, truncated). The rest is never downloaded, so an endless
    or huge body cannot exhaust the memory (engine/core/platform/bounded_download.py).
    """
    return await read_truncated(response, cap)


def decode_body(response: httpx.Response, data: bytes) -> str:
    """Text of a (possibly truncated) body with the charset the server declared (UTF-8 otherwise)."""
    encoding = response.charset_encoding
    if not encoding:                                       # the page's own <meta charset> (latin-1 pages garbled)
        found = re.search(rb"<meta[^>]+charset=[\"']?([A-Za-z0-9_.:-]+)", data[:4096], re.I)
        encoding = found.group(1).decode("ascii") if found else "utf-8"
    try:
        return data.decode(encoding, errors="replace")
    except LookupError:                                    # unknown charset name
        return data.decode("utf-8", errors="replace")


class FetchWebpageTool(Tool):
    name = "fetch_webpage"
    read_only = True
    group = "web"
    description = (
        "Downloads a web page and returns its readable text (a long page: a preview, the rest saved for read_file). "
        "After web_search, to read sources. Files: download_file."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "url": {"type": "string", "description": "http(s) URL"},
            "include_links": {"type": "boolean", "description": "Also the links"},
            "include_media": {"type": "boolean", "description": "Also images and videos"},
            "render_javascript": {"type": "boolean", "description": "Headless browser, for JavaScript sites"},
            "question": {"type": "string", "description": "Optional: what you need from it (returns the answer)"},
        },
        "required": ["url"],
    }
    annotations = ToolAnnotations(open_world_hint=True)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        url = str(arguments.get("url", "")).strip()
        if not url.startswith(("http://", "https://")):
            return ToolResult.failure("invalid URL (it must start with http:// or https://)")
        await context.status(msg("Reading page: {url}", url=url))
        # Users connected from the network: never the engine's headless browser (it follows redirects / DNS rebinding
        # to the engine or the LAN unchecked); the plain download below checks every request, redirects included
        if arguments.get("render_javascript") and not context.restricted:
            from engine.tools.web.headless_browser import dump_rendered_dom

            html = (await dump_rendered_dom(url))[:MAX_PAGE_BYTES]
            return await page_question.page_result(self._format_page, html, url, arguments, context)
        try:
            async with asyncio.timeout(PAGE_DEADLINE_S):
                async with httpx.AsyncClient(timeout=45, headers=HTTP_HEADERS, follow_redirects=True,
                                             **network_limits(context)) as client:
                    async with client.stream("GET", url) as response:
                        if response.status_code >= 400:
                            return ToolResult.failure(f"the page answered HTTP {response.status_code}; try "
                                                      "view_webpage or another source")
                        content_type = response.headers.get("content-type", "")
                        pdf = page_reading.is_pdf(content_type, str(response.url))
                        if pdf:
                            data, _ = await read_capped(response, page_reading.MAX_PDF_BYTES)
                            title, text = await asyncio.to_thread(page_reading.pdf_text, data)
                            if text:
                                return await asyncio.to_thread(page_reading.text_page, title, text,
                                                               str(response.url), context)
                        if "html" not in content_type and "text" not in content_type and "json" not in content_type:
                            return ToolResult.failure(f"The resource is not a text page ({content_type or 'no content type'}). "
                                                      "Use download_file to save it.")
                        data, _ = await read_capped(response, MAX_PAGE_BYTES)    # never more than the cap in memory
        except TimeoutError:
            return ToolResult.failure(f"the page did not finish loading in {PAGE_DEADLINE_S:g} s (a slow or stalled "
                                      "server): use another source")
        text = decode_body(response, data)
        if "html" not in content_type:
            # Plain text / JSON: saved whole, the model gets the first lines
            output = await asyncio.to_thread(saved_page_output, context.services, context.conversation_id,
                                             str(response.url), text, f"URL: {response.url}\n\n")
            services: SettingsView = context.services
            return ToolResult(truncate(output, services.settings.agent.max_tool_output_chars))
        # Parsing large pages is slow: it is done outside the event loop
        return await page_question.page_result(self._format_page, text, str(response.url), arguments, context)

    @staticmethod
    def _format_page(html: str, url: str, arguments: dict, context: ToolContext) -> ToolResult:
        """Readable text of the page with links, images and iframes when requested."""
        parser = ReadableTextParser(url)
        parser.feed(html)
        services: ConversationStorage = context.services
        number = services.sources.for_conversation(context.conversation_id).register(url, parser.title, read=True)
        # The full text (with all the links) goes to a Markdown file of the chat; the model gets a preview and the path
        markdown = page_markdown(url, parser.title, parser.text(), parser.links)
        output = saved_page_output(context.services, context.conversation_id, url, markdown,
                                   f"SOURCE [{number}]\nTITLE: {parser.title.strip()}\nURL: {url}\n\n")
        if arguments.get("include_links"):
            links = "\n".join(f"- {text} -> {href}" for text, href in parser.links[:80])
            output += f"\n\nLINKS:\n{links}"
        if arguments.get("include_media"):
            images = "\n".join(f"- {alt or '(no alt)'} -> {src}" for alt, src in parser.images[:60])
            frames = "\n".join(f"- {src}" for src in parser.iframes[:30])
            og_images = re.findall(r'<meta[^>]+(?:property|name)="(?:og:image|twitter:image)"[^>]+content="([^"]+)"', html)
            output += f"\n\nIMAGES:\n{images or '(none)'}\n\nIFRAME/VIDEO:\n{frames or '(none)'}"
            if og_images:
                output += "\n\nPREVIEW IMAGE (og:image):\n" + "\n".join(og_images[:3])
        return ToolResult(truncate(output, services.settings.agent.max_tool_output_chars))


class DownloadFileTool(Tool):
    name = "download_file"
    group = "web"
    description = (
        "Downloads a file from a URL (max 2 GB) into the chat's downloads folder, never over an existing file, and "
        "returns its path."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "url": {"type": "string", "description": "http(s) URL"},
            "filename": {"type": "string", "description": "Name (omitted: from the URL)"},
        },
        "required": ["url"],
    }
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=True)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        url = str(arguments.get("url", "")).strip()
        if not url.startswith(("http://", "https://")):
            return ToolResult.failure("invalid URL")
        name = safe_filename(str(arguments.get("filename") or "") or Path(urlparse(url).path).name or "download")
        folder = context.workspace / "downloads"
        folder.mkdir(parents=True, exist_ok=True)
        target = free_path(folder / name)               # an earlier download with the same name is never replaced
        partial = target.with_name(f".{target.name}.part")
        await context.status(msg("Downloading {url}", url=url))
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(600, connect=20), headers=HTTP_HEADERS,
                                         follow_redirects=True, **network_limits(context)) as client:
                # complete: published under a name still free now; interrupted, refused or too large: no half file
                target, size = await download_to_file(client, url, lambda: free_path(target), partial=partial,
                                                      max_bytes=MAX_DOWNLOAD_BYTES, ok_status={200})
        except DownloadStatusError as exc:
            return ToolResult.failure(f"HTTP {exc.status}")
        except DownloadTooLarge:
            return ToolResult.failure("file too large (over 2 GB)")
        return ToolResult(f"File downloaded: {target} ({size / 1024:.1f} KB)", files=[target])


class LookAtImageUrlTool(Tool):
    name = "look_at_image_url"
    read_only = True
    group = "web"
    description = (
        "Downloads an image from a URL (photo, webcam, chart; max 40 MB) and the vision model answers the question. "
        "Webcam: web_search, then fetch_webpage(include_media=true). Local images: analyze_image."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "url": {"type": "string", "description": "Image URL"},
            "question": {"type": "string", "default": "Describe the image in detail.", "description": "What to look for"},
        },
        "required": ["url"],
    }
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                  open_world_hint=True)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        url = str(arguments.get("url", "")).strip()
        if not url.startswith(("http://", "https://")):
            return ToolResult.failure("invalid URL")
        await context.status(msg("Downloading the image {url}", url=url))
        try:
            async with asyncio.timeout(PAGE_DEADLINE_S):
                async with httpx.AsyncClient(timeout=60, headers=HTTP_HEADERS, follow_redirects=True,
                                             **network_limits(context)) as client:
                    async with client.stream("GET", url) as response:
                        content_type = response.headers.get("content-type", "")
                        if response.status_code != 200 or not content_type.startswith("image/"):
                            return ToolResult.failure(f"it is not an image (HTTP {response.status_code}, {content_type}). "
                                                      "Look for the direct URL of the image with "
                                                      "fetch_webpage(include_media=true).")
                        content, truncated = await read_capped(response, MAX_IMAGE_BYTES)
        except TimeoutError:
            return ToolResult.failure(f"the image did not finish downloading in {PAGE_DEADLINE_S:g} s: try another URL")
        if truncated:
            return ToolResult.failure(f"the image is too large (over {MAX_IMAGE_BYTES // 1024 ** 2} MB)")
        subtype = content_type.split("/", 1)[1].split(";")[0].strip().lower().replace("jpeg", "jpg")
        extension = "." + (re.sub(r"[^a-z0-9]+", "", subtype.split("+")[0])[:10] or "img")   # image/svg+xml -> .svg
        folder = context.workspace / "downloads"
        folder.mkdir(parents=True, exist_ok=True)
        target = free_path(folder / f"web_image_{datetime.now():%Y%m%d_%H%M%S}{extension}")
        target.write_bytes(content)
        await context.status(msg("Looking at the image with the vision model"))
        question = arguments.get("question") or "Describe the image in detail."
        services: MediaBackends = context.services
        answer = await services.vision.describe_path(target, question)
        fetched_at = response.headers.get("last-modified") or "not given by the server"
        return ToolResult(
            f"Image downloaded to {target} (last-modified date according to the server: {fetched_at}).\nAnalysis:\n{answer}",
            files=[target],
        )
