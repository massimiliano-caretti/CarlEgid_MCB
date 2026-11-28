"""
The user's own browser, driven through the CarlEgid extension (integrations/browser-carlegid), opt-in per browser session.

The extension asks the engine for work: a long poll (POST /api/browser/agent/poll) with its pairing token, over the same
local channel as its other requests; the engine never connects to the browser. Nothing is sent to the browser unless the
user switched "Let CarlEgid use this browser" on in the extension's popup (each poll says so); switching it off ends
every pending command at once and the extension stops asking.

  UserBrowserChannel   the commands for the extension and their results, and what the extension last reported (switched
                       on, when it last asked, the tabs CarlEgid may use: the ones it opened and the ones the user
                       shared). `sessions`: one session per chat (BrowserSessionManager) whose page is a UserBrowserPage
  UserBrowserPage      the BrowserPage the browser tool drives for target "user_browser": ONE tab of the user's browser,
                       opened by CarlEgid (open) or shared by the user (use_tab). A committing action the user confirmed
                       carries confirmed=true: the extension refuses submits, log-ins, payments and secret fields without
                       it. Every address the tab reports goes through the request filter (the site rules): a refused
                       site's page is never read
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from engine.core.ids import new_id
from engine.integrations.browser.backend import BrowserError, BrowserPage, LaunchOptions, PageSnapshot
from engine.integrations.browser.sessions import BrowserSessionManager

logger = logging.getLogger(__name__)

POLL_WAIT_S = 20.0                 # a poll without work answers after this long (the extension asks again at once)
ALIVE_S = 45.0                     # the extension asked within this time: it is connected
COMMAND_TIMEOUT_S = 40.0           # a navigation in a slow page included
RELEASE_TIMEOUT_S = 5.0
MAX_QUEUED = 32
MAX_TABS = 50

NOT_CONNECTED = ("the user's browser is not available: the CarlEgid extension is not connected, or the user has not "
                 "switched on \"Let CarlEgid use this browser\" in its popup. Ask the user to switch it on (it stays on "
                 "until they stop it or close the browser), or use the agent's own browser (target agent).")
SWITCHED_OFF = "the user switched off \"Let CarlEgid use this browser\": stop using their browser"


# --------------------------------------------------------------------------- #
# The command queue of the extension
# --------------------------------------------------------------------------- #

@dataclass
class _Command:
    id: str
    payload: dict
    future: asyncio.Future = field(repr=False)


def _tab_entry(item: Any) -> dict | None:
    """A tab as the extension reports it: id, title, address, whether CarlEgid opened it or the user shared it."""
    if not isinstance(item, dict) or not isinstance(item.get("id"), int):
        return None
    return {"id": item["id"], "title": str(item.get("title") or "")[:200], "url": str(item.get("url") or "")[:500],
            "agent": bool(item.get("agent")), "shared": bool(item.get("shared")), "active": bool(item.get("active"))}


class UserBrowserChannel:
    """One channel: the owner's browser at this computer (the routes accept only the owner's pairing)."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self.enabled = False
        self.last_seen: float | None = None
        self.tabs: list[dict] = []
        self._queue: list[_Command] = []
        self._pending: dict[str, _Command] = {}
        self._waiters: set[asyncio.Future] = set()
        self.sessions = BrowserSessionManager(launcher=self._launch, kind="user_browser")

    async def _launch(self, options: LaunchOptions) -> "UserBrowserPage":
        return UserBrowserPage(self, options)

    # ------------------------------------------------------------------ #
    # The extension's side (the routes)
    # ------------------------------------------------------------------ #

    def report(self, enabled: bool, tabs: list | None = None) -> None:
        """What the extension says at each poll; switched off = every pending command fails at once."""
        if bool(enabled) != self.enabled:
            logger.info("User browser control %s by the user", "switched on" if enabled else "switched off")
        self.enabled = bool(enabled)
        self.last_seen = self._clock()
        if tabs is not None:
            self.tabs = [entry for entry in (_tab_entry(item) for item in tabs[:MAX_TABS]) if entry]
        if not self.enabled:
            self.tabs = []
            self._fail_all(SWITCHED_OFF)

    async def poll(self, enabled: bool, tabs: list | None = None, wait_s: float | None = None) -> list[dict]:
        """The commands for the extension, waiting up to wait_s for one (an empty list = ask again)."""
        self.report(enabled, tabs)
        if not self.enabled:
            return []
        wait_s = POLL_WAIT_S if wait_s is None else wait_s
        if not self._queue and wait_s > 0:
            waiter = asyncio.get_running_loop().create_future()
            self._waiters.add(waiter)
            try:
                await asyncio.wait_for(waiter, timeout=wait_s)
            except asyncio.TimeoutError:
                pass
            finally:
                self._waiters.discard(waiter)
        commands = []
        while self._queue:
            command = self._queue.pop(0)
            if not command.future.done():
                commands.append({"id": command.id, **command.payload})
        self.last_seen = self._clock()
        return commands

    def resolve(self, command_id: str, result: Any) -> bool:
        """The extension's answer to a command. False when the command is unknown or already ended."""
        command = self._pending.get(command_id)
        if command is None or command.future.done():
            return False
        command.future.set_result(result if isinstance(result, dict) else {"error": "invalid answer from the browser"})
        return True

    # ------------------------------------------------------------------ #
    # The engine's side (UserBrowserPage, the browser tool)
    # ------------------------------------------------------------------ #

    def problem(self) -> str | None:
        """Why the user's browser cannot be used now (None = connected and switched on)."""
        if not self.enabled or self.last_seen is None or self._clock() - self.last_seen > ALIVE_S:
            return NOT_CONNECTED
        return None

    async def call(self, command: str, timeout_s: float = COMMAND_TIMEOUT_S, **arguments) -> dict:
        """Sends a command and waits for its result; a refusal or an error of the browser raises BrowserError."""
        problem = self.problem()
        if problem:
            raise BrowserError(problem)
        if len(self._pending) >= MAX_QUEUED:
            raise BrowserError("too many commands are waiting for the user's browser: try again in a moment")
        entry = _Command(new_id(), {"command": command, **arguments}, asyncio.get_running_loop().create_future())
        self._pending[entry.id] = entry
        self._queue.append(entry)
        for waiter in list(self._waiters):
            if not waiter.done():
                waiter.set_result(None)
        try:
            result = await asyncio.wait_for(entry.future, timeout=timeout_s)
        except asyncio.TimeoutError:
            raise BrowserError(f"the user's browser did not answer within {timeout_s:.0f}s ({command})") from None
        finally:
            self._pending.pop(entry.id, None)
            if entry in self._queue:
                self._queue.remove(entry)
        if result.get("error"):
            raise BrowserError(f"the user's browser refused {command}: {str(result['error'])[:300]}")
        return result

    def _fail_all(self, reason: str) -> None:
        for command in list(self._pending.values()):
            if not command.future.done():
                command.future.set_exception(BrowserError(reason))
        self._queue.clear()
        for waiter in list(self._waiters):
            if not waiter.done():
                waiter.set_result(None)

    def shared_tab(self, tab: int) -> dict | None:
        return next((entry for entry in self.tabs if entry["id"] == tab), None)


# --------------------------------------------------------------------------- #
# One tab of the user's browser as a BrowserPage
# --------------------------------------------------------------------------- #

class UserBrowserPage(BrowserPage):
    visible = True                       # the user's own window: they see every action
    always_confirm_secrets = True        # a secret field is typed only after its dialog, full access or not

    def __init__(self, channel: UserBrowserChannel, options: LaunchOptions):
        self.channel, self.options = channel, options
        self.tab: int | None = None
        self.shared = False              # a tab the user shared (False = one CarlEgid opened)
        self.blocked, self.dialogs = [], []
        self._confirmed = False
        self._url = ""

    def confirm(self, confirmed: bool) -> None:
        self._confirmed = bool(confirmed)

    def _take_confirmed(self) -> bool:
        """The user's confirmation covers the next acting command only."""
        confirmed, self._confirmed = self._confirmed, False
        return confirmed

    async def _refused(self, url: str) -> str | None:
        if self.options.request_filter is None or not url:
            return None
        if not url.startswith(("http://", "https://")):
            return "CarlEgid only uses web pages (http/https) of your browser"
        return await self.options.request_filter(url)

    async def _send(self, command: str, timeout_s: float = COMMAND_TIMEOUT_S, **arguments) -> dict:
        if self.tab is None:
            raise BrowserError("no tab of the user's browser is in use: start with open(url) or use_tab(tab)")
        result = await self.channel.call(command, timeout_s=timeout_s, tab=self.tab, **arguments)
        url = str(result.get("url") or "")
        if url:
            self._url = url
            problem = await self._refused(url)
            if problem:
                raise BrowserError(f"the tab is now on a refused site ({problem}): CarlEgid does not read or use it. "
                                   "Go back, or open another site.")
        return result

    async def goto(self, url: str) -> None:
        problem = await self._refused(url)
        if problem:
            self.blocked.append(f"{url[:160]} ({problem})")
            raise BrowserError(f"address refused: {problem}")
        if self.tab is None:
            result = await self.channel.call("open_tab", url=url)
            if not isinstance(result.get("tab"), int):
                raise BrowserError("the user's browser did not open the tab")
            self.tab, self.shared, self._url = result["tab"], False, str(result.get("url") or url)
        else:
            await self._send("navigate", url=url)

    async def attach(self, tab: int) -> None:
        """Uses a tab the user shared (the extension refuses any other)."""
        self.tab, self.shared = tab, True
        try:
            await self._send("attach")
        except BrowserError:
            self.tab = None
            raise

    async def snapshot(self) -> PageSnapshot:
        result = await self._send("snapshot", max_elements=self.options.max_elements, max_text=self.options.max_text_chars)
        return PageSnapshot.from_dict(result.get("snapshot") or {})

    async def click(self, ref: str) -> None:
        await self._send("click", ref=ref, confirmed=self._take_confirmed())

    async def fill(self, ref: str, text: str) -> None:
        await self._send("type", ref=ref, text=text, confirmed=self._take_confirmed())

    async def select(self, ref: str, option: str) -> str:
        return str((await self._send("select", ref=ref, option=option, confirmed=self._take_confirmed())).get("chosen") or option)

    async def press(self, key: str, ref: str | None = None) -> None:
        await self._send("press", key=key, ref=ref, confirmed=self._take_confirmed())

    async def scroll(self, direction: str) -> None:
        await self._send("scroll", direction=direction)

    async def back(self) -> None:
        await self._send("back")

    async def screenshot(self, target: Path) -> Path:
        from engine.integrations.browser_extension import decode_image

        image = decode_image(str((await self._send("screenshot")).get("image") or ""))
        if image is None:
            raise BrowserError("the user's browser gave no screenshot of the tab")
        target = target.with_suffix(f".{image[1]}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(image[0])
        return target

    async def console_errors(self) -> list[str]:
        entries = (await self._send("console")).get("errors") or []
        return [str(entry)[:500] for entry in entries[:50]]

    async def url(self) -> str:
        return self._url

    async def close(self) -> None:
        """Ends CarlEgid's use of the tab; the tab itself stays open in the user's browser."""
        if self.tab is None or self.channel.problem():
            self.tab = None
            return
        try:
            await self._send("release", timeout_s=RELEASE_TIMEOUT_S)
        except BrowserError as exc:
            logger.debug("User browser tab not released: %s", exc)
        self.tab = None
