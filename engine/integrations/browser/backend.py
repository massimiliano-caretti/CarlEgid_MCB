"""
Browser backends of the browser agent.

Page model:
  Element        one interactive element of the page with a short stable ref ("e5"): the ref is written into the
                 element itself (data-carlegid-ref), so it stays the same across snapshots of the same page
  PageSnapshot   url, title, the interactive elements (accessibility-tree-like list) and an excerpt of the visible text

BrowserPage is what the tool drives (goto, snapshot, click, fill, select, press, scroll, back, screenshot, close);
tests use a fake implementation. PlaywrightPage drives Chromium through the Python Playwright package.

Detection (never installs anything, detection.py): the Python package `playwright`, then the browser build it
expects, or else the Google Chrome / Chromium installed on the system. The legacy headless browser of view_webpage
cannot click or type, so it is not a fallback for actions: without Playwright the tool reports how to install it.
The browser pane (UNS-26) asks a page for frame(), live() and user_input(): pane_page.py for Playwright, None or a
refusal for a browser that cannot give them (the user's own browser through the extension).

Network safety: every request of the page (navigations, redirects, sub-resources, popups) goes through the
request filter given at launch (safety.UrlPolicy), so blocked domains and private/local addresses are never reached.
"""

from __future__ import annotations

import asyncio
import logging
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable

from engine.integrations.browser.detection import (INSTALL_HINT, Availability, detect_backend,  # noqa: F401
                                                  display_available)

logger = logging.getLogger(__name__)

REF_PATTERN = re.compile(r"^e\d{1,6}$")
VIEWPORT = {"width": 1280, "height": 900}
SETTLE_MS = 1500                     # after an action: wait (bounded) for the navigation / DOM to settle
SCROLL_PIXELS = 700
MAX_CONSOLE = 50                     # console lines kept per page (the newest)
CONSOLE_LINE_CHARS = 300

RequestFilter = Callable[[str], Awaitable[str | None]]     # url -> reason to block it (None = allowed)
AddressFilter = Callable[[str, int], Awaitable[str | None]]   # (connected address, port) -> reason to drop the page


@dataclass
class Element:
    ref: str
    tag: str
    type: str = ""
    role: str = ""
    name: str = ""                     # accessible name / visible text
    label: str = ""
    placeholder: str = ""
    field_name: str = ""               # name / id attribute
    autocomplete: str = ""
    value: str = ""
    href: str = ""
    form: str = ""                     # ref of the form ("f1"), "" when outside a form
    form_action: str = ""
    form_method: str = ""
    options: list[str] = field(default_factory=list)
    checked: bool | None = None
    disabled: bool = False
    commit: str = ""                   # the user's-browser extension's own reading: it would submit / log in / pay...

    @classmethod
    def from_dict(cls, data: dict) -> "Element":
        known = {key: data[key] for key in cls.__dataclass_fields__ if key in data and data[key] is not None}
        known["options"] = [str(option) for option in (known.get("options") or [])]
        return cls(**known)

    @property
    def kind(self) -> str:
        """Short role shown to the model: link, button, textbox, password, checkbox, select..."""
        if self.tag == "a":
            return "link"
        if self.tag == "select":
            return "select"
        if self.tag == "textarea":
            return "textbox"
        if self.tag == "input":
            if self.type in ("submit", "button", "reset", "image"):
                return "button"
            if self.type in ("checkbox", "radio", "password", "file", "range", "date", "color"):
                return self.type
            return "textbox"
        if self.tag == "button":
            return "button"
        return self.role or self.tag

    @property
    def display_name(self) -> str:
        return self.name or self.label or self.placeholder or self.field_name or ""


@dataclass
class PageSnapshot:
    url: str = ""
    title: str = ""
    elements: list[Element] = field(default_factory=list)
    text: str = ""
    total_elements: int = 0           # interactive elements on the page (the list may be capped)
    text_length: int = 0

    @classmethod
    def from_dict(cls, data: dict) -> "PageSnapshot":
        elements = [Element.from_dict(item) for item in (data.get("elements") or []) if isinstance(item, dict)]
        return cls(url=str(data.get("url") or ""), title=str(data.get("title") or ""), elements=elements,
                   text=str(data.get("text") or ""), total_elements=int(data.get("total") or len(elements)),
                   text_length=int(data.get("text_length") or 0))

    def element(self, ref: str) -> Element | None:
        return next((element for element in self.elements if element.ref == ref), None)

    def form_elements(self, form: str) -> list[Element]:
        return [element for element in self.elements if form and element.form == form]

    @property
    def forms(self) -> set[str]:
        return {element.form for element in self.elements if element.form}


@dataclass
class LaunchOptions:
    headless: bool = True
    request_filter: RequestFilter | None = None
    # The address each response was actually served from, checked again (DNS rebinding): a page served from a blocked
    # address is replaced by about:blank and the next action fails with the reason (server.rebinding_guard)
    address_filter: AddressFilter | None = None
    navigation_timeout_s: float = 30.0
    action_timeout_s: float = 15.0
    max_elements: int = 80
    max_text_chars: int = 3000


class BrowserError(RuntimeError):
    """An action failed in a way the model can fix (unknown ref, element not editable, timeout...)."""


class BrowserPage(ABC):
    """One browser window/tab driven by the agent."""

    visible: bool = False
    blocked: list[str]                 # requests refused by the filter since the last call of take_blocked()
    dialogs: list[str]                 # JavaScript dialogs (alert/confirm) seen since the last take_dialogs()
    console: list[str]                 # console errors / warnings and page errors since the last take_console()

    @abstractmethod
    async def goto(self, url: str) -> None: ...

    @abstractmethod
    async def snapshot(self) -> PageSnapshot: ...

    @abstractmethod
    async def click(self, ref: str) -> None: ...

    @abstractmethod
    async def fill(self, ref: str, text: str) -> None: ...

    @abstractmethod
    async def select(self, ref: str, option: str) -> str: ...

    @abstractmethod
    async def press(self, key: str, ref: str | None = None) -> None: ...

    @abstractmethod
    async def scroll(self, direction: str) -> None: ...

    @abstractmethod
    async def back(self) -> None: ...

    @abstractmethod
    async def screenshot(self, target: Path) -> Path: ...

    @abstractmethod
    async def url(self) -> str: ...

    @abstractmethod
    async def close(self) -> None: ...

    def allow_dialogs(self, allowed: bool) -> None:
        """JavaScript confirm() dialogs are accepted only during an action the user confirmed (else dismissed)."""

    def confirm(self, confirmed: bool) -> None:
        """The user explicitly confirmed the action about to run (the user's browser passes it to its extension)."""

    def take_blocked(self) -> list[str]:
        items, self.blocked = list(getattr(self, "blocked", [])), []
        return items

    def take_dialogs(self) -> list[str]:
        items, self.dialogs = list(getattr(self, "dialogs", [])), []
        return items

    def take_console(self) -> list[str]:
        items, self.console = list(getattr(self, "console", [])), []
        return items

    async def frame(self, quality: int, width: int) -> bytes | None:
        """A JPEG of the visible page at most `width` pixels wide, for the browser pane (None: no picture here)."""
        return None

    async def live(self, on_frame: Callable[[bytes], None]) -> Callable[[], Awaitable[None]] | None:
        """Pictures on every repaint while the pane watches (on_frame(jpeg)); the stopper, None when not available."""
        return None

    async def user_input(self, kind: str, values: dict) -> None:
        """The user's own click / text / key / scroll / back / reload from the pane, while they hold the page."""
        raise BrowserError("this browser cannot be driven from the pane")

    async def describe_target(self, kind: str, values: dict) -> dict:
        """What a click or a text from the pane acts on (role, name, secret field): {} when nothing can be said."""
        return {}

    def note_console(self, line: str) -> None:
        """One console line of the page (bounded: the newest MAX_CONSOLE are kept)."""
        console = self.__dict__.setdefault("console", [])
        console.append(str(line)[:CONSOLE_LINE_CHARS])
        del console[:-MAX_CONSOLE]


Launcher = Callable[[LaunchOptions], Awaitable[BrowserPage]]


# --------------------------------------------------------------------------- #
# Playwright
# --------------------------------------------------------------------------- #

# Interactive elements of the page, in document order, with a stable ref written into each element
SNAPSHOT_JS = r"""
({maxElements, maxText}) => {
  const W = window;
  W.__carlegidRefs = W.__carlegidRefs || 0;
  W.__carlegidForms = W.__carlegidForms || 0;
  const selector = 'a[href], button, input, select, textarea, summary, [onclick], [contenteditable=""], ' +
    '[contenteditable="true"], [role=button], [role=link], [role=checkbox], [role=radio], [role=tab], ' +
    '[role=menuitem], [role=option], [role=switch], [role=combobox], [role=textbox]';
  const clean = (text) => (text || '').replace(/\s+/g, ' ').trim().slice(0, 100);
  const visible = (el) => {
    if ((el.getAttribute('type') || '').toLowerCase() === 'hidden') return false;
    const box = el.getBoundingClientRect();
    if (box.width === 0 && box.height === 0) return false;
    const style = getComputedStyle(el);
    return style.visibility !== 'hidden' && style.display !== 'none';
  };
  const labelOf = (el) => {
    const aria = el.getAttribute('aria-label');
    if (aria) return aria;
    const by = el.getAttribute('aria-labelledby');
    if (by) return by.split(/\s+/).map((id) => document.getElementById(id)?.innerText || '').join(' ');
    if (el.labels && el.labels.length) return el.labels[0].innerText;
    const wrapping = el.closest('label');
    return wrapping ? wrapping.innerText : '';
  };
  const formRef = (form) => {
    if (!form) return '';
    if (!form.dataset.carlegidForm) form.dataset.carlegidForm = 'f' + (++W.__carlegidForms);
    return form.dataset.carlegidForm;
  };
  const elements = [];
  let total = 0;
  for (const el of document.querySelectorAll(selector)) {
    if (!visible(el)) continue;
    total++;
    if (elements.length >= maxElements) continue;
    if (!el.dataset.carlegidRef) el.dataset.carlegidRef = 'e' + (++W.__carlegidRefs);
    const tag = el.tagName.toLowerCase();
    const type = (el.getAttribute('type') || '').toLowerCase();
    const form = el.form || el.closest('form');
    let name = '';
    if (tag === 'input' && ['submit', 'button', 'reset'].includes(type)) name = el.value || type;
    else if (tag === 'input' && type === 'image') name = el.alt || el.value || 'image';
    else if (!['input', 'select', 'textarea'].includes(tag)) name = el.innerText || el.querySelector('img[alt]')?.alt || '';
    const item = {
      ref: el.dataset.carlegidRef, tag, type, role: el.getAttribute('role') || '',
      name: clean(el.getAttribute('aria-label') || name || el.getAttribute('title') || ''),
      label: clean(labelOf(el)), placeholder: clean(el.getAttribute('placeholder')),
      field_name: clean(el.getAttribute('name') || el.id || ''), autocomplete: clean(el.getAttribute('autocomplete')),
      href: tag === 'a' ? el.href : '', form: formRef(form),
      form_action: form && form.getAttribute('action') ? form.action : '',
      form_method: form ? (form.getAttribute('method') || 'get').toLowerCase() : '',
      disabled: !!el.disabled, checked: ['checkbox', 'radio'].includes(type) ? !!el.checked : null,
      value: '', options: [],
    };
    if (tag === 'select') {
      item.options = Array.from(el.options).slice(0, 25).map((option) => clean(option.text));
      item.value = clean(el.selectedOptions[0]?.text);
    } else if (tag === 'textarea' || (tag === 'input' && !['submit', 'button', 'reset', 'image', 'checkbox', 'radio'].includes(type))) {
      item.value = type === 'password' ? (el.value ? '********' : '') : clean(el.value);
    } else if (el.isContentEditable) {
      item.value = clean(el.innerText);
    }
    elements.push(item);
  }
  const text = document.body ? document.body.innerText || '' : '';
  return {url: location.href, title: document.title, elements, total, text: text.slice(0, maxText),
          text_length: text.length};
}
"""


class PlaywrightPage(BrowserPage):
    def __init__(self, options: LaunchOptions):
        self.options = options
        self.visible = not options.headless
        self.blocked = []
        self.dialogs = []
        self.console = []
        self._accept_dialogs = False
        self._playwright = None
        self._browser = None
        self._context = None
        self._page = None
        self._new_pages: list[Any] = []
        self._dialog_tasks: set[asyncio.Task] = set()
        self.rebinding: str | None = None        # why the page was dropped (address_filter), until the next action

    async def start(self, executable: str | None) -> "PlaywrightPage":
        from playwright.async_api import async_playwright

        self._playwright = await async_playwright().start()
        try:
            self._browser = await self._playwright.chromium.launch(
                headless=self.options.headless, executable_path=executable,
                args=["--no-first-run", "--no-default-browser-check", "--disable-extensions"])
            # Isolated temporary profile: no access to the user's own browser data (cookies, passwords)
            self._context = await self._browser.new_context(accept_downloads=False, viewport=VIEWPORT,
                                                            service_workers="block")
            self._context.set_default_timeout(self.options.action_timeout_s * 1000)
            self._context.set_default_navigation_timeout(self.options.navigation_timeout_s * 1000)
            await self._context.route("**/*", self._route)
            if hasattr(self._context, "route_web_socket"):        # Playwright >= 1.48: WebSockets bypass route()
                await self._context.route_web_socket(lambda url: True, self._route_web_socket)
            elif self.options.request_filter is not None:
                logger.warning("This Playwright has no route_web_socket: WebSocket connections of the pages "
                               "are not checked by the address policy (update Playwright)")
            self._context.on("page", lambda page: self._new_pages.append(page))   # tabs opened by the page
            self._page = await self._context.new_page()
            # the context's "page" event fires for new_page() too: not a tab the page opened (review 2026-10-29)
            self._new_pages[:] = [page for page in self._new_pages if page is not self._page]
            self._watch(self._page)
        except BaseException:
            await self.close()
            raise
        return self

    def _watch(self, page) -> None:
        page.on("dialog", self._on_dialog)
        page.on("console", self._on_console)
        page.on("pageerror", lambda error: self.note_console(f"page error: {error}"))
        if self.options.address_filter is not None:
            page.on("response", lambda response: self._keep(self._check_address(page, response)))

    def _keep(self, coroutine) -> None:
        """Runs a page event handler; kept referenced until it ends (the loop holds only weak references)."""
        task = asyncio.ensure_future(coroutine)
        self._dialog_tasks.add(task)
        task.add_done_callback(self._dialog_tasks.discard)

    async def _check_address(self, page, response) -> None:
        """A response served from a blocked address (the name was re-resolved after the check): drop the page."""
        try:
            served = await response.server_addr()
        except Exception:
            return                                   # cached / served by the browser itself: nothing to check
        if not served or not served.get("ipAddress"):
            return
        try:
            problem = await self.options.address_filter(str(served["ipAddress"]), int(served.get("port") or 0))
        except Exception as exc:                     # a broken check must not keep the page
            problem = f"address check failed: {exc}"
        if not problem:
            return
        self.rebinding = problem
        self.blocked.append(f"{str(response.url)[:160]} (served from {served['ipAddress']}: {problem})")
        try:
            await page.goto("about:blank")           # stops the page's scripts at once
        except Exception as exc:
            logger.debug("Page not cleared after a blocked address: %s", exc)

    def _raise_if_dropped(self) -> None:
        if self.rebinding:
            reason, self.rebinding = self.rebinding, None
            raise BrowserError(f"the page was dropped: it was served from a blocked address ({reason}). "
                               "Do not retry this site.")

    def _on_console(self, message) -> None:
        kind = getattr(message, "type", "")
        if kind in ("error", "warning"):
            location = getattr(message, "location", None) or {}
            where = f" ({location.get('url', '')}:{location.get('lineNumber', '')})" if location.get("url") else ""
            self.note_console(f"{kind}: {getattr(message, 'text', '')}{where}")

    def _on_dialog(self, dialog) -> None:
        # The event loop keeps only weak references to tasks: kept here until the dialog is answered (a collected
        # task would leave the page blocked on its alert / confirm)
        task = asyncio.ensure_future(self._dialog(dialog))
        self._dialog_tasks.add(task)
        task.add_done_callback(self._dialog_tasks.discard)

    async def _dialog(self, dialog) -> None:
        self.dialogs.append(f"{dialog.type}: {dialog.message[:200]}")
        try:
            if self._accept_dialogs or dialog.type == "alert":
                await dialog.accept()
            else:
                await dialog.dismiss()           # confirm()/prompt()/beforeunload outside a confirmed action: refused
        except Exception as exc:
            logger.debug("Dialog not handled: %s", exc)

    async def _route_web_socket(self, ws) -> None:
        """The address policy of _route applied to WebSockets (ws:// is checked as http://, wss:// as https://)."""
        url = ws.url
        problem = None
        if self.options.request_filter is not None:
            checked = "http" + url[2:] if url.startswith("ws") else url
            try:
                problem = await self.options.request_filter(checked)
            except Exception as exc:              # a broken check must not open everything
                problem = f"address check failed: {exc}"
        if problem:
            self.blocked.append(f"{url[:160]} ({problem})")
            await ws.close(code=1008, reason="blocked by the address policy")
        else:
            ws.connect_to_server()

    async def _route(self, route) -> None:
        url = route.request.url
        problem = None
        if self.options.request_filter is not None and not url.startswith(("data:", "blob:", "about:")):
            try:
                problem = await self.options.request_filter(url)
            except Exception as exc:              # a broken check must not open everything
                problem = f"address check failed: {exc}"
        if problem:
            self.blocked.append(f"{url[:160]} ({problem})")
            await route.abort("blockedbyclient")
        else:
            await route.continue_()

    def allow_dialogs(self, allowed: bool) -> None:
        self._accept_dialogs = allowed

    @property
    def page(self):
        return self._page

    async def _settle(self) -> None:
        """After an action: switch to a tab it opened, then wait (bounded) for the page to settle."""
        if self._new_pages:
            opened = self._new_pages[-1]
            self._new_pages.clear()
            if opened is not self._page:                # never watched twice (review 2026-10-29)
                self._page = opened
                self._watch(self._page)
        try:
            await self._page.wait_for_load_state("domcontentloaded", timeout=self.options.navigation_timeout_s * 1000)
            await self._page.wait_for_load_state("networkidle", timeout=SETTLE_MS)
        except Exception:
            pass                                   # long-polling pages never get idle: what is there is enough
        self._raise_if_dropped()

    def _locator(self, ref: str):
        if not REF_PATTERN.match(ref or ""):
            raise BrowserError(f"invalid ref {ref!r}: use a ref such as e5 from the latest snapshot")
        return self._page.locator(f'[data-carlegid-ref="{ref}"]').first

    async def _existing(self, ref: str):
        locator = self._locator(ref)
        if await locator.count() == 0:
            raise BrowserError(f"no element {ref} on the page any more: take a new snapshot")
        return locator

    async def goto(self, url: str) -> None:
        await self._page.goto(url, wait_until="domcontentloaded")
        await self._settle()

    async def snapshot(self) -> PageSnapshot:
        self._raise_if_dropped()
        data = await self._page.evaluate(SNAPSHOT_JS, {"maxElements": self.options.max_elements,
                                                       "maxText": self.options.max_text_chars})
        return PageSnapshot.from_dict(data or {})

    async def click(self, ref: str) -> None:
        await (await self._existing(ref)).click()
        await self._settle()

    async def fill(self, ref: str, text: str) -> None:
        await (await self._existing(ref)).fill(text)

    async def select(self, ref: str, option: str) -> str:
        locator = await self._existing(ref)
        try:
            chosen = await locator.select_option(label=option)
        except Exception:
            chosen = await locator.select_option(value=option)
        await self._settle()
        return ", ".join(chosen)

    async def press(self, key: str, ref: str | None = None) -> None:
        if ref:
            await (await self._existing(ref)).press(key)
        else:
            await self._page.keyboard.press(key)
        await self._settle()

    async def scroll(self, direction: str) -> None:
        delta = -SCROLL_PIXELS if direction == "up" else SCROLL_PIXELS
        await self._page.mouse.wheel(0, delta)
        await asyncio.sleep(0.3)

    async def back(self) -> None:
        await self._page.go_back(wait_until="domcontentloaded")
        await self._settle()

    async def screenshot(self, target: Path) -> Path:
        self._raise_if_dropped()
        target.parent.mkdir(parents=True, exist_ok=True)
        await self._page.screenshot(path=str(target))
        return target

    async def url(self) -> str:
        return self._page.url if self._page is not None else ""

    async def frame(self, quality: int, width: int) -> bytes | None:
        from engine.integrations.browser import pane_page
        return await pane_page.frame(self, quality, width)

    async def live(self, on_frame):
        from engine.integrations.browser import pane_page
        return await pane_page.live(self, on_frame)

    async def user_input(self, kind: str, values: dict) -> None:
        from engine.integrations.browser import pane_page
        await pane_page.user_input(self, kind, values)

    async def describe_target(self, kind: str, values: dict) -> dict:
        from engine.integrations.browser import pane_page
        return await pane_page.describe_target(self, kind, values)

    async def close(self) -> None:
        for closer in (getattr(self._context, "close", None), getattr(self._browser, "close", None),
                       getattr(self._playwright, "stop", None)):
            if closer is None:
                continue
            try:
                await asyncio.wait_for(closer(), timeout=10)
            except Exception as exc:
                logger.debug("Browser not closed cleanly: %s", exc)
        self._context = self._browser = self._playwright = self._page = None


async def launch_playwright(options: LaunchOptions) -> BrowserPage:
    availability = detect_backend()
    if not availability.ok:
        raise BrowserError(f"browser agent unavailable: {availability.reason}")
    return await PlaywrightPage(options).start(availability.executable)
