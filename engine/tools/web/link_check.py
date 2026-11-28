"""
check_links: are these links really usable from here? (read-only, group "web")

A model asked for "a Rai 1 stream that works, and make sure of it" tends to list links it never opened. This tool opens
up to MAX_LINKS links with one bounded GET each (same HTTP conventions as fetch_webpage: its user agent and headers,
redirects followed, and for users connected from the network every request - redirects included - checked against
public addresses only, engine/core/network.public_only_hooks) and reports per link:

  final URL after the redirects, HTTP status, content type, and the flags
    geo_blocked            HTTP 451, or the page / final address says the content is not available in this country
    login_or_paywall       HTTP 401/402, a log-in / subscription address, or "subscribe to continue"-like text
    video_player_present   a <video> element, an HLS (.m3u8) / DASH (.mpd) manifest, a known web player, or the
                           link itself is a stream manifest / media file
  and a verdict: reachable | geo_blocked | blocked (403) | login_or_paywall | dead | not_checked.

Honest by design: "reachable" means the server answered, not that the video plays; a stream is confirmed only by
opening it (play_media / view_webpage). The check runs from this computer's network, so it sees the geo-blocks the
user sees there. Geo-blocks are reported, never worked around (the result says to mention only official legal options).
Only the visible text of a page is searched for geo / log-in wording (scripts often carry those messages for other
content); player markers are looked for in the whole HTML. At most MAX_BODY_BYTES of a body are read.
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from urllib.parse import urlparse

import httpx

from engine.core.i18n import msg
from engine.tools.framework.base import Tool, ToolContext, ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.web.web import HTTP_HEADERS, ReadableTextParser, decode_body, network_limits, read_capped
from engine.core.service_views import SettingsView

logger = logging.getLogger(__name__)

MAX_LINKS = 8
MAX_BODY_BYTES = 1024 ** 2               # enough for the player markers of a page, never a whole video
TIMEOUT = httpx.Timeout(15, connect=8)
LINK_DEADLINE_S = 25.0                   # one slow server never holds the whole check

REACHABLE, GEO_BLOCKED, BLOCKED, LOGIN, DEAD, NOT_CHECKED = (
    "reachable", "geo_blocked", "blocked", "login_or_paywall", "dead", "not_checked")

# Multilingual page wording (what sites write), matched on the lower-cased visible text
GEO_TEXT = re.compile(
    r"(?:not|isn't|is not) available (?:in|from) your (?:country|region|area|location|territory)|"
    r"unavailable in your (?:country|region|area|location)|"
    r"geo-?(?:blocked|block|restricted|restriction)|"
    r"non (?:è |e' |é )?disponibile (?:nel tuo paese|nella tua (?:area|zona|regione)|all'estero|dall'estero|"
    r"fuori (?:dall'italia|dal territorio)|in questo paese)|"
    r"(?:visibile|disponibile|fruibile) solo (?:in italia|dall'italia|sul territorio italiano)|"
    r"n'est pas disponible dans votre (?:pays|région)|no (?:está )?disponible en tu (?:país|región)|"
    r"in (?:deinem|ihrem) land nicht verfügbar|não está disponível no seu país")
GEO_URL = re.compile(r"geo-?block|geo_block|georestrict|geo-?restrict|not-?available-?in-?your-?country")
LOGIN_URL = re.compile(r"/(?:login|log-in|signin|sign-in|sign_in|accedi|auth|account/login|subscribe|abbonati|"
                       r"paywall)(?:[/?.#]|$)")
LOGIN_TEXT = re.compile(
    r"(?:subscribe|sign in|log in|login|register) to (?:continue|read|watch|view)|subscribers only|for subscribers|"
    r"(?:abbonati|accedi|registrati) per (?:continuare|leggere|vedere|guardare)|riservato agli abbonati|"
    r"contenuto riservato|paywall|abonnez-vous pour|suscríbete para|inicia sesión para|melde dich an, um")
PLAYER_HTML = re.compile(
    r"<video\b|\.m3u8\b|\.mpd\b|application/(?:x-mpegurl|vnd\.apple\.mpegurl|dash\+xml)|hls(?:\.min)?\.js|"
    r"dash(?:\.all)?(?:\.min)?\.js|dashjs|video\.js|videojs|jwplayer|shaka-player|theoplayer|bitmovin|clappr|"
    r"flowplayer|youtube(?:-nocookie)?\.com/embed/|player\.vimeo\.com|dailymotion\.com/embed")
STREAM_TYPES = ("application/x-mpegurl", "application/vnd.apple.mpegurl", "application/dash+xml", "video/", "audio/")
TEXT_TYPES = ("html", "text/", "xml", "json")

HONEST_NOTE = ("Reachable means the server answered from this computer's network, not that the content plays: a "
               "stream is confirmed only by opening it (play_media / view_webpage).")
GEO_NOTE = ("Geo-blocked links: mention only official legal options (e.g. the broadcaster's international service), "
            "never VPNs or other ways around the block.")


@dataclass
class LinkReport:
    url: str
    final_url: str = ""
    status: int | None = None
    content_type: str = ""
    redirects: int = 0
    geo_blocked: bool = False
    login_or_paywall: bool = False
    video_player_present: bool = False
    verdict: str = NOT_CHECKED
    detail: str = ""

    def line(self, number: int) -> str:
        flags = [name for name, on in (("geo_blocked", self.geo_blocked), ("login_or_paywall", self.login_or_paywall),
                                       ("video_player_present", self.video_player_present)) if on]
        parts = [f"verdict: {self.verdict}"]
        if self.status is not None:
            parts.append(f"HTTP {self.status}")
        if self.content_type:
            parts.append(self.content_type)
        parts.append("flags: " + (", ".join(flags) if flags else "none"))
        text = f"{number}. {self.url}\n   " + " | ".join(parts)
        if self.final_url and self.final_url != self.url:
            text += f"\n   final URL ({self.redirects} redirect{'s' if self.redirects != 1 else ''}): {self.final_url}"
        if self.detail:
            text += f"\n   {self.detail}"
        return text


def classify(report: LinkReport, body_html: str = "") -> LinkReport:
    """Flags and verdict of an answered request (status, final URL, content type and the first part of the body)."""
    content_type = report.content_type.lower()
    final = (report.final_url or report.url).lower()
    parsed = urlparse(final)
    path = parsed.path + ("?" + parsed.query if parsed.query else "")
    visible = ""
    if body_html and "html" in content_type:
        parser = ReadableTextParser(report.final_url or report.url)
        try:
            parser.feed(body_html)
            visible = parser.text().lower()
        except Exception:                                  # a broken page: the raw text is still worth a look
            visible = ""
    elif body_html:
        visible = body_html.lower()
    status = report.status or 0
    report.geo_blocked = status == 451 or bool(GEO_URL.search(final)) or bool(GEO_TEXT.search(visible))
    report.login_or_paywall = status in (401, 402) or bool(LOGIN_URL.search(path)) or bool(LOGIN_TEXT.search(visible))
    if content_type.startswith(STREAM_TYPES):
        report.video_player_present = True
        report.detail = "the link itself is a stream manifest / media file"
    else:
        report.video_player_present = bool(body_html) and bool(PLAYER_HTML.search(body_html.lower()))
    if report.geo_blocked:
        report.verdict = GEO_BLOCKED
    elif status == 403:
        report.verdict = BLOCKED
        report.detail = ("refused from here (HTTP 403): possibly geo-blocked or refusing automated requests - "
                         "open it with view_webpage before calling it blocked or working")
    elif report.login_or_paywall:
        report.verdict = LOGIN
    elif status in (404, 410) or status >= 500:
        report.verdict = DEAD
        report.detail = report.detail or ("server error" if status >= 500 else "page not found")
    elif 200 <= status < 400:
        report.verdict = REACHABLE
    else:
        report.verdict = DEAD
    return report


def make_client(context: ToolContext) -> httpx.AsyncClient:
    """The HTTP client of the check: fetch_webpage's headers, redirects followed, public-only for network users."""
    return httpx.AsyncClient(timeout=TIMEOUT, headers=HTTP_HEADERS, follow_redirects=True, **network_limits(context))


async def check_one(client: httpx.AsyncClient, url: str) -> LinkReport:
    report = LinkReport(url=url)
    if not url.startswith(("http://", "https://")):
        report.detail = "invalid URL (it must start with http:// or https://)"
        return report
    try:
        async with client.stream("GET", url) as response:
            report.status = response.status_code
            report.final_url = str(response.url)
            report.redirects = len(response.history)
            report.content_type = response.headers.get("content-type", "").split(";")[0].strip()
            body = ""
            if any(kind in report.content_type.lower() for kind in TEXT_TYPES):
                data, _ = await read_capped(response, MAX_BODY_BYTES)
                body = decode_body(response, data)
        return classify(report, body)
    except PermissionError as exc:                         # public-only guard (network users): never bypassed
        report.detail = f"not checked: {exc}"
    except httpx.TimeoutException:
        report.verdict, report.detail = DEAD, "no answer within the time limit"
    except httpx.HTTPError as exc:
        report.verdict, report.detail = DEAD, f"no answer ({type(exc).__name__})"
    return report


class CheckLinksTool(Tool):
    name = "check_links"
    read_only = True
    group = "web"
    description = (
        "Checks up to 8 links before you give them to the user: final URL, HTTP status, type, verdict (reachable / "
        "geo_blocked / blocked / login_or_paywall / dead), video player or stream. When the user wants links that "
        "WORK; reachable is not playable."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "urls": {"type": "array", "items": {"type": "string"},
                     "description": "Links (beyond 8 ignored)"},
        },
        "required": ["urls"],
    }
    annotations = ToolAnnotations(open_world_hint=True)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        raw = arguments.get("urls")
        values = raw if isinstance(raw, list) else [raw] if raw else []
        urls: list[str] = []
        for value in values:
            url = str(value or "").strip()
            if url.lower().startswith("www."):
                url = "https://" + url
            if url and url not in urls:
                urls.append(url)
        if not urls:
            return ToolResult.failure("no URL to check: pass urls=[...]")
        dropped = max(0, len(urls) - MAX_LINKS)
        urls = urls[:MAX_LINKS]
        await context.status(msg("Checking {count} links", count=len(urls)))
        async with make_client(context) as client:
            async def bounded(url: str) -> LinkReport:
                try:
                    return await asyncio.wait_for(check_one(client, url), LINK_DEADLINE_S)
                except asyncio.TimeoutError:
                    return LinkReport(url=url, verdict=DEAD, detail="no answer within the time limit")
            reports = await asyncio.gather(*(bounded(url) for url in urls))
        lines = [report.line(i) for i, report in enumerate(reports, 1)]
        if dropped:
            lines.append(f"({dropped} more link{'s' if dropped != 1 else ''} not checked: at most {MAX_LINKS} per call)")
        lines.append(HONEST_NOTE)
        if any(report.geo_blocked or report.verdict == BLOCKED for report in reports):
            lines.append(GEO_NOTE)
        services: SettingsView = context.services
        return ToolResult(truncate("\n".join(lines), services.settings.agent.max_tool_output_chars))
