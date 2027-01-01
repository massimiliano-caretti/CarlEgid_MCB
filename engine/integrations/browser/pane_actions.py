"""
What the user does from the browser pane (UNS-26), on the same browser session the agent uses in that chat
(services.browsers). Imported by the pane's routes on first use.

  state(...)        the pane's view: is a browser open, its page, who holds it, whether the agent's browser can run
                    here (detection.detect_backend: Playwright's own build, else the installed Chrome, with the note
                    saying why), the WEB button, the steps and the newest picture's id
  open_url(...)     the address bar: under every web rule of the agent's browser (browser_agent.allowed_domains /
                    blocked_domains and private addresses for every request, the WEB button, also checked live per
                    request) plus the user's allowed and blocked sites of UNS-14 (agent.research_*_sites and the
                    user's saved ones: engine/tools/web/site_rules.py) for the address typed and the page it ends on
                    after redirects. A browser started here for a temporary chat starts inside that chat's scope, so
                    its throw-away profile and every file it writes stay in TEMPORARY_CHAT/<chat>
  hold(...)         take over / hand back: while the user holds the page the agent's browser tool only looks at it
                    (engine/tools/web/browser.py WHILE_HELD); handing back gives the tool a fresh snapshot
  user_input(...)   a click, text, key, scroll, back, forward or reload, only while the user holds the page, one at a
                    time with the agent's actions (the session's lock); typed text is logged only as its length.
                    A click or a text names what it acts on (the element's role and accessible name, never a value),
                    and while the chat records a workflow ("Record a workflow into a skill") every action of the
                    user here becomes a step of that recording (GRK-07: a skill from a demonstration)
  close(...)        closes the chat's browser (its feed forgets every step and picture)

Only the owner reaches these (the routes' require_owner): network users never get a browser of CarlEgid's.
"""

from __future__ import annotations

import asyncio
import re
import time
from typing import TYPE_CHECKING, Any

from engine.core.i18n import msg
from engine.integrations.browser import pane_feed
from engine.integrations.browser.backend import LaunchOptions
from engine.integrations.browser.detection import Availability, detect_backend, display_available
from engine.integrations.browser.safety import UrlPolicy, with_web_button

LOCK_WAIT_S = 20.0                        # the agent's action in progress finishes first
DETECTION_TTL_S = 30.0
INPUT_NAMES = {"click": "clicked on the page", "key": "pressed {key}", "scroll": "scrolled", "back": "went back",
               "forward": "went forward", "reload": "reloaded the page"}
_detected: tuple[float, Availability] | None = None

if TYPE_CHECKING:
    from engine.core.service_views import BrowserAccess


class PaneRefused(Exception):
    """Refused with a reason the pane shows (HTTP 409 / 400 in the routes)."""

    def __init__(self, message: str, status: int = 409):
        super().__init__(str(message))
        self.message = message                    # a Localizable (engine.core.i18n.msg): the pane translates it
        self.status = status


async def availability() -> Availability:
    """detect_backend() at most every DETECTION_TTL_S (it only looks at folders, in a thread)."""
    global _detected
    if _detected is None or time.monotonic() - _detected[0] > DETECTION_TTL_S:
        _detected = (time.monotonic(), await asyncio.to_thread(detect_backend))
    return _detected[1]


def _error(exc: BaseException) -> str:
    lines = str(exc).splitlines()
    return f"{type(exc).__name__}: {lines[0][:300]}" if lines else type(exc).__name__


def _config(settings: Any):
    from engine.core.settings import BrowserAgentSettings
    return getattr(settings, "browser_agent", None) or BrowserAgentSettings()


def enabled(settings: Any) -> bool:
    return str(_config(settings).enabled).lower() not in ("off", "false", "no")


def normalize_url(url: str) -> str:
    url = str(url or "").strip()
    if url and not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", url):
        url = "https://" + url
    return url


def _temporary_layout(conversation_id: str):
    from engine.storage import temporary_chat
    return temporary_chat.layout_of(conversation_id)


async def state(services: BrowserAccess, user_id: str | None, conversation_id: str) -> dict:
    from engine.core.platform import net_block

    session = services.browsers.peek(conversation_id)
    feed = pane_feed.feed_of(conversation_id)
    found = await availability()
    snapshot = getattr(session, "snapshot", None)
    view = feed.view() if feed is not None and session is not None else {"steps": [], "current": None}
    current = view["current"] or {}
    return {"open": session is not None, "held": bool(getattr(session, "held", False)),
            "visible": bool(getattr(session, "visible", False)),
            "url": current.get("url") or getattr(snapshot, "url", "") or "",
            "title": current.get("title") or getattr(snapshot, "title", "") or "",
            "enabled": enabled(services.settings), "available": bool(found.ok), "reason": found.reason,
            "note": found.note, "web_blocked": net_block.blocked_for(user_id),
            "temporary": _temporary_layout(conversation_id) is not None, **view}


async def rules_problem(settings: Any, user_id: str | None, url: str, policy: UrlPolicy | None = None) -> str | None:
    """Why the user may not open this address from the pane (None: allowed)."""
    policy = policy or UrlPolicy.from_settings(settings)
    problem = await with_web_button(policy.check, user_id)(url)
    if problem:
        return problem
    from engine.agents.specialists import research_plan      # the user's allowed / blocked sites (UNS-14)
    verdict = research_plan.effective_rules(settings, user_id).verdict(url)
    return f"{verdict} (your allowed and blocked sites)" if verdict else None


def launch_options(settings: Any, user_id: str | None, policy: UrlPolicy) -> LaunchOptions:
    """The agent's browser as the tool starts it (headless unless browser_agent.headless is off and a screen exists)."""
    config = _config(settings)
    guard = bool(getattr(getattr(settings, "server", None), "rebinding_guard", True))
    return LaunchOptions(headless=bool(config.headless) or not display_available(),
                         request_filter=with_web_button(policy.check, user_id),
                         address_filter=policy.address_problem if guard else None,
                         navigation_timeout_s=float(config.navigation_timeout_s),
                         action_timeout_s=float(config.action_timeout_s),
                         max_elements=int(config.max_elements), max_text_chars=int(config.max_text_chars))


async def _locked(session: Any):
    try:
        await asyncio.wait_for(session.lock.acquire(), timeout=LOCK_WAIT_S)
    except asyncio.TimeoutError:
        raise PaneRefused(msg("CarlEgid is still acting on the page: try again in a moment")) from None


async def _started(services: BrowserAccess, settings: Any, user_id: str | None, conversation_id: str, policy: UrlPolicy):
    session = services.browsers.peek(conversation_id)
    if session is not None:
        return session                           # the agent's own browser of the chat, as it is (never restarted)
    found = await availability()
    if not found.ok:
        raise PaneRefused(msg("The browser cannot start here: {reason}", reason=found.reason))
    from engine.storage import temporary_chat
    try:
        with temporary_chat.turn(_temporary_layout(conversation_id)):   # a temporary chat's: inside its folder
            return await services.browsers.open(conversation_id, launch_options(settings, user_id, policy))
    except PaneRefused:
        raise
    except Exception as exc:
        raise PaneRefused(msg("The browser could not start: {error}", error=_error(exc))) from exc


async def open_url(services: BrowserAccess, user_id: str | None, conversation_id: str, raw_url: str) -> dict:
    settings = services.settings
    if not enabled(settings):
        raise PaneRefused(msg("The browser agent is turned off (settings: browser_agent.enabled)"))
    url = normalize_url(raw_url)
    if not url:
        raise PaneRefused(msg("Write an address"), status=400)
    policy = UrlPolicy.from_settings(settings)
    problem = await rules_problem(settings, user_id, url, policy)
    if problem:
        raise PaneRefused(msg("Address refused: {problem}", problem=problem))
    session = await _started(services, settings, user_id, conversation_id, policy)
    await _locked(session)
    try:
        try:
            await session.page.goto(url)
        except Exception as exc:
            blocked = session.page.take_blocked()
            raise PaneRefused(msg("Address refused: {problem}", problem=blocked[0]) if blocked else
                              msg("The page did not open: {error}", error=_error(exc))) from exc
        landed = await session.page.url()
        problem = await rules_problem(settings, user_id, landed, policy) if landed.startswith("http") else None
        if problem:                                # a redirect to a site the rules refuse: the page is not kept
            await session.page.goto("about:blank")
            raise PaneRefused(msg("The page went on to {url}, refused: {problem}", url=landed[:160], problem=problem))
        session.snapshot = await session.page.snapshot()
        session.record(f"the user opened {url} in the browser pane", by="user")
        _demonstrated(services, user_id, conversation_id, {"action": "open", "url": landed or url})
    finally:
        session.lock.release()
    return await state(services, user_id, conversation_id)


def _session(services: BrowserAccess, conversation_id: str):
    session = services.browsers.peek(conversation_id)
    if session is None:
        raise PaneRefused(msg("No browser is open in this chat"))
    return session


async def hold(services: BrowserAccess, user_id: str | None, conversation_id: str, on: bool) -> dict:
    session = _session(services, conversation_id)
    if bool(on) != session.held:
        if on:
            session.held = True
            session.record("the user took over the page in the browser pane", by="user")
        else:
            await _locked(session)
            try:
                session.snapshot = await session.page.snapshot()     # the tool decides on the page as it is now
            except Exception:
                session.snapshot = None
            finally:
                session.held = False
                session.lock.release()
            session.record("the user handed the page back to CarlEgid", by="user")
        feed = pane_feed.feed_of(conversation_id)
        if feed is not None:
            feed.state_changed()
    return await state(services, user_id, conversation_id)


def describe_input(kind: str, values: dict, target: dict | None = None) -> str:
    target = target or {}
    where = f" «{target['name']}» ({target.get('role') or 'element'})" if target.get("name") else ""
    if kind == "text":
        secret = " (a secret field)" if target.get("secret") else ""
        return f"the user typed {len(str(values.get('text') or ''))} characters{' into' + where if where else ' on the page'}{secret}"
    if kind == "click" and where:
        return f"the user clicked{where}"
    return "the user " + INPUT_NAMES.get(kind, kind).format(key=str(values.get("key") or ""))


def _demonstrated(services: BrowserAccess, user_id: str | None, conversation_id: str, step: dict) -> None:
    """One step of the user's own in a workflow being recorded in this chat (nothing when none is)."""
    recorder = getattr(services, "workflow_recorder", None)          # created by the first recording only
    recording = recorder.get(conversation_id, user_id) if recorder is not None else None
    if recording is not None:
        recording.add_browser_step(step)


async def user_input(services: BrowserAccess, user_id: str | None, conversation_id: str, kind: str, values: dict) -> dict:
    from engine.integrations.browser.backend import BrowserError

    session = _session(services, conversation_id)
    if not session.held:
        raise PaneRefused(msg("Take over the page first: CarlEgid is using it"))
    await _locked(session)
    try:
        target = await session.page.describe_target(kind, values)
        await session.page.user_input(kind, values)
    except BrowserError as exc:
        raise PaneRefused(msg("Not sent to the page: {problem}", problem=str(exc)), status=400) from exc
    except Exception as exc:
        raise PaneRefused(msg("The action on the page failed: {error}", error=_error(exc))) from exc
    finally:
        session.lock.release()
    blocked = session.page.take_blocked()
    session.record(describe_input(kind, values, target), by="user")
    snapshot = getattr(session, "snapshot", None)
    _demonstrated(services, user_id, conversation_id, {
        "action": kind, "role": target.get("role", ""), "name": target.get("name", ""),
        "secret": bool(target.get("secret")), "key": str(values.get("key") or "") if kind == "key" else "",
        "chars": len(str(values.get("text") or "")) if kind == "text" else 0,
        "url": getattr(snapshot, "url", "") or ""})
    return {**await state(services, user_id, conversation_id), "blocked": blocked[:3]}


async def close(services: BrowserAccess, user_id: str | None, conversation_id: str) -> dict:
    await services.browsers.close_conversation(conversation_id)
    return await state(services, user_id, conversation_id)


def note_stop(services: BrowserAccess, conversation_id: str) -> None:
    session = services.browsers.peek(conversation_id)
    if session is not None:
        session.record("the user stopped CarlEgid from the browser pane", by="user")
