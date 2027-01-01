"""
browser action 'preview' (T41): the agent checks a page of the development server it started (shell_session start),
through the existing Playwright backend: a screenshot of the page and the errors of its console, so it can verify a
change of the user interface.

  local only     the address must be http(s)://localhost, 127.0.0.1 or [::1] on a port that is not CarlEgid's own
                 (engine / interface: a page driven from this computer would act with the owner's powers); any other
                 host is refused before anything starts. Use action=open for web sites.
  its own page   a separate, headless browser session of the chat (sessions.preview_key) whose filter lets the page
                 reach this computer's servers except CarlEgid's ports, and everything else only as the browser
                 agent's address policy allows; the agent's main browser session is untouched. It is read-only: no
                 click, no typing, nothing submitted.
  result         title, address, the console errors and warnings and the page errors (uncaught exceptions), the
                 requests the filter blocked, the screenshot (a file of the result) and the start of the visible text;
                 with `text` the vision model also looks at the screenshot for that.
"""

from __future__ import annotations

import ipaddress
import logging
from datetime import datetime
from urllib.parse import urlsplit

from engine.core.i18n import msg
from engine.integrations.browser.backend import BrowserError, LaunchOptions
from engine.integrations.browser.safety import UrlPolicy
from engine.integrations.browser.sessions import preview_key
from engine.security.guards.url_guard import protected_ports
from engine.tools.framework.base import ToolContext, ToolResult, truncate
from engine.core.service_views import MediaBackends

logger = logging.getLogger(__name__)

LOCAL_NAMES = {"localhost", "127.0.0.1", "::1"}
MAX_CONSOLE_LINES = 30
PREVIEW_TEXT_CHARS = 1500


def local_url(url: str) -> str:
    """The address as a preview opens it (http:// added when the scheme is missing)."""
    url = (url or "").strip()
    return url if "://" in url else f"http://{url}"


def local_problem(url: str) -> str | None:
    """Why `url` is not a local development server the preview may open (None = it is)."""
    try:
        parts = urlsplit(url)
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        return "not a valid address"
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return "only http(s) addresses"
    if parts.username or parts.password:
        return "an address with a user name or password"
    if parts.hostname.lower() not in LOCAL_NAMES:
        return f"{parts.hostname} is not this computer: only localhost, 127.0.0.1 or [::1]"
    if port in protected_ports():
        return "the address points to CarlEgid itself"
    return None


def _loopback(host: str) -> bool:
    host = (host or "").strip("[]").lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.split("%")[0]).is_loopback
    except ValueError:
        return False


def preview_filters(policy: UrlPolicy):
    """(request filter, served-address filter): this computer's servers but CarlEgid's, the rest as the policy says."""
    def own_port(port: int) -> str | None:
        return "the address points to CarlEgid itself" if port in protected_ports() else None

    async def request_filter(url: str) -> str | None:
        try:
            parts = urlsplit(url)
            port = parts.port or (443 if parts.scheme == "https" else 80)
        except ValueError:
            return "not a valid address"
        if parts.scheme in ("http", "https", "ws", "wss") and _loopback(parts.hostname or ""):
            return own_port(port)
        return await policy.check(url)

    async def address_filter(address: str, port: int) -> str | None:
        return own_port(int(port or 0)) if _loopback(address) else await policy.address_problem(address, port)

    return request_filter, address_filter


async def preview(arguments: dict, context: ToolContext, config, manager) -> ToolResult:
    url = local_url(str(arguments.get("url") or ""))
    problem = local_problem(url)
    if problem:
        return ToolResult.failure(f"preview is only for a local development server (http://localhost:PORT): {problem}. "
                                  "Use action=open for web sites.")
    services: MediaBackends = context.services
    request_filter, address_filter = preview_filters(UrlPolicy.from_settings(services.settings))
    options = LaunchOptions(headless=True, request_filter=request_filter, address_filter=address_filter,
                            navigation_timeout_s=float(config.navigation_timeout_s),
                            action_timeout_s=float(config.action_timeout_s),
                            max_elements=int(config.max_elements), max_text_chars=int(config.max_text_chars))
    await context.status(msg("Previewing {url}", url=url))
    try:
        session = await manager.open(preview_key(context.conversation_id), options)
    except BrowserError as exc:
        return ToolResult.failure(str(exc))
    except Exception as exc:
        logger.warning("Preview browser not started: %s", exc)
        return ToolResult.failure(f"the browser could not start: {type(exc).__name__}: {str(exc)[:300]}")
    async with session.lock:
        page = session.page
        page.take_console(), page.take_blocked()              # only what this page load says
        try:
            await page.goto(url)
        except Exception as exc:
            first = (str(exc).splitlines() or [""])[0][:200]
            return ToolResult.failure(f"nothing answered at {url} ({type(exc).__name__}: {first}). Is the server "
                                      "running? Check it with shell_session action='logs'.")
        snapshot = await page.snapshot()
        target = context.workspace / "outputs" / f"preview_{datetime.now():%Y%m%d_%H%M%S_%f}.png"
        files, lines = [], [f"Preview of {snapshot.url or url}: {snapshot.title or '(no title)'}"]
        try:
            shot = await page.screenshot(target)
            files.append(shot)
            lines.append(f"Screenshot: {shot}")
        except Exception as exc:
            lines.append(f"(screenshot not available: {type(exc).__name__}: {str(exc)[:200]})")
        console = page.take_console()
        lines.append(f"Console errors and warnings ({len(console)}):" if console else "No console errors or warnings.")
        lines += [f"  {line}" for line in console[:MAX_CONSOLE_LINES]]
        blocked = page.take_blocked()
        if blocked:
            lines.append(f"Requests blocked by the safety rules: {'; '.join(blocked[:5])}")
        session.record(f"preview {url}")
    question = str(arguments.get("text") or "").strip()
    if question and files:
        try:
            await context.status(msg("Looking at the page with the vision model"))
            lines.append(f"Observation:\n{await services.vision.describe_path(files[0], question)}")
        except Exception as exc:
            lines.append(f"(vision not available: {type(exc).__name__}: {str(exc)[:200]})")
    text = snapshot.text.strip()
    if text:
        lines.append(f"Visible text (start):\n{text[:PREVIEW_TEXT_CHARS]}")
    limit = int(getattr(services.settings.agent, "max_tool_output_chars", 12000) or 12000)
    return ToolResult(truncate("\n".join(lines), limit), files=files)
