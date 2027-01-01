"""
A fake browser page for the browser pane's tests (UNS-26): a scripted site, the request filter of the launch applied
to every address it opens, a JPEG-looking picture per page, live pictures the test pushes by hand and the user's own
input recorded.
"""

from __future__ import annotations

from pathlib import Path

from engine.integrations.browser.backend import BrowserError, BrowserPage, LaunchOptions, PageSnapshot

JPEG = b"\xff\xd8\xff\xe0fake-jpeg"
SITE = {"https://news.example.org/": "News", "https://news.example.org/a": "Article",
        "https://other.example.net/": "Other"}


class PanePage(BrowserPage):
    def __init__(self, options: LaunchOptions, redirects: dict | None = None):
        self.options, self.redirects = options, redirects or {}
        self.visible = not options.headless
        self.blocked, self.dialogs, self.console = [], [], []
        self.current = "about:blank"
        self.inputs: list[tuple[str, dict]] = []
        self.frames_taken = 0
        self.on_frame = None
        self.live_stopped = 0
        self.closed = False

    async def goto(self, url: str) -> None:
        target = self.redirects.get(url, url)
        for address in dict.fromkeys([url, target]):
            if address.startswith("http") and self.options.request_filter is not None:
                problem = await self.options.request_filter(address)
                if problem:
                    self.blocked.append(f"{address} ({problem})")
                    raise BrowserError(f"blocked: {problem}")
        self.current = target

    async def snapshot(self) -> PageSnapshot:
        return PageSnapshot(url=self.current, title=SITE.get(self.current, ""), text="text")

    async def click(self, ref: str) -> None:
        self.inputs.append(("agent-click", {"ref": ref}))

    async def fill(self, ref: str, text: str) -> None: ...

    async def select(self, ref: str, option: str) -> str:
        return option

    async def press(self, key: str, ref: str | None = None) -> None: ...

    async def scroll(self, direction: str) -> None: ...

    async def back(self) -> None: ...

    async def screenshot(self, target: Path) -> Path:
        target.write_bytes(JPEG)
        return target

    async def url(self) -> str:
        return self.current

    async def close(self) -> None:
        self.closed = True

    async def frame(self, quality: int, width: int) -> bytes | None:
        self.frames_taken += 1
        return JPEG + self.current.encode()

    async def live(self, on_frame):
        self.on_frame = on_frame

        async def stop() -> None:
            self.live_stopped += 1
            self.on_frame = None
        return stop

    async def user_input(self, kind: str, values: dict) -> None:
        if kind == "boom":
            raise BrowserError("unknown input 'boom'")
        self.inputs.append((kind, dict(values)))


def launcher(pages: list, redirects: dict | None = None):
    """A launcher that keeps every page it made in `pages`."""
    async def launch(options: LaunchOptions) -> BrowserPage:
        page = PanePage(options, redirects)
        pages.append(page)
        return page
    return launch
