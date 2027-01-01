"""
The full action set of the desktop agent, each action verified (DESK-08). Imported on use only (a desktop session,
the bench, the demo), never at start-up; no model-facing tool is registered for it (DESK-D4).

  Executor        runs ONE mode (DESK-04): in guide and simulation it sends nothing at all (NotInMode before any
                  input); in background only an element's own accessibility action or text of an authorised program;
                  in direct the real pointer and keyboard. Before every input: the desktop's priority stop and a pending
                  trusted confirmation (backends.input_refusal). Every input program is counted (inputs), so "zero
                  input" is measured, not assumed

  pointer         click (left / right / middle, single / double), hover, scroll, drag (press, moves in steps,
                  release: one xdotool program, so a stop kills it and DESK-03 releases the button)
  text            Unicode (IT/EN layouts, accents, emoji): through the element's own text interface where it has one
                  (AT-SPI insert at the caret, read back: the "measured, verified direct write"), else xdotool in short
                  chunks (a stop ends it between two) with the per-character delay measured for that program
                  (TYPE_DELAYS) or today's 20 ms: never a blanket zero. Newlines and capitals missing from the
                  keyboard as keys (backends.xdotool_segments). The paste path is not used (it would need the
                  clipboard, which the agent never reads nor writes)
  keys            combinations and shortcuts; modifiers held for a click or a drag are tracked and ALWAYS released
                  (with_modifiers), and after every action the X server's held keys and buttons are checked and any
                  left down is released (and said)
  windows / apps  list, focus, move, resize, minimise; open an app by its name (localised names of its desktop entry
                  included), a folder, a file, a web address, a mail draft with subject and body only (never a
                  recipient, never sent); tabs, menus, zoom, selection, find, back / forward / reload as keys (VERBS)
  waits / state   wait until a text changes or a window appears (polled every 50 ms, never a fixed sleep); read an
                  element's text and states

Each action returns an Outcome with its VERIFIED consequence: the text read back, the focus, the state, the window
that changed, the held inputs released; "unverified" says what could not be checked.
"""

from __future__ import annotations

import asyncio
import configparser
import hashlib
import json
import os
import time
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Awaitable, Callable

from engine.tools.desktop import modes as desktop_modes

DEFAULT_TYPE_DELAY_MS = 20       # today's xdotool typing (backends.TYPE_DELAY_MS)
# Program class -> the per-character delay measured to type correctly there (scripts/bench/desktop_bench.py
# --measure-typing): only measured programs get a shorter one
TYPE_DELAYS: dict[str, int] = {}
CHUNK_CHARS = 64                 # long text goes in chunks: a stop ends it between two
DRAG_STEPS = 8
DRAG_STEP_S = 0.01
WAIT_EVERY_S = 0.05
ACTION_TIMEOUT_S = 15.0
BUTTONS = {"left": "1", "middle": "2", "right": "3"}
SCROLL_BUTTONS = {"up": "4", "down": "5", "left": "6", "right": "7"}
MODIFIERS = ("ctrl", "alt", "shift", "super")
VERBS = {"next_tab": "ctrl+Tab", "previous_tab": "ctrl+shift+Tab", "new_tab": "ctrl+t", "close_tab": "ctrl+w",
         "menu": "F10", "context_menu": "shift+F10", "zoom_in": "ctrl+plus", "zoom_out": "ctrl+minus",
         "zoom_reset": "ctrl+0", "select_all": "ctrl+a", "find": "ctrl+f", "back": "alt+Left", "forward": "alt+Right",
         "reload": "F5", "undo": "ctrl+z", "redo": "ctrl+shift+z", "save": "ctrl+s"}
WEB_SCHEMES = ("http", "https")


class NotInMode(PermissionError):
    """The executor's mode does not send this input (DESK-04): nothing was sent."""


class InputRefused(PermissionError):
    """The desktop is stopped or a trusted confirmation is pending: nothing was sent."""


@dataclass
class Outcome:
    ok: bool
    action: str
    detail: str = ""
    verified: bool = False
    consequence: str = ""
    inputs: int = 0                  # input programs / element actions this action sent
    ms: float = 0.0
    released: tuple = ()             # (keycodes, buttons) left down and released afterwards

    def as_dict(self) -> dict:
        return {"ok": self.ok, "action": self.action, "detail": self.detail, "verified": self.verified,
                "consequence": self.consequence, "inputs": self.inputs, "ms": self.ms,
                "released": list(self.released)}


async def _xdotool(*args: str, timeout_s: float = ACTION_TIMEOUT_S) -> tuple[int, str]:
    from engine.tools.desktop.control import run_xdotool

    return await run_xdotool(*args, timeout_s=timeout_s)


async def _launch(argv: list[str]) -> tuple[int, str]:
    """A program started for the owner (an app, a folder, a web address): detached, never waited for."""
    from engine.core.platform import spawn

    try:
        process = await spawn.start(*argv, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
                                    start_new_session=True)
    except FileNotFoundError:
        return 127, f"{argv[0]} is not installed"
    return 0, f"started (pid {process.pid})"


class _X11:
    """The X11 reads the verification needs (the system's libX11; None where there is no X server)."""

    @staticmethod
    def _call(name: str, *args):
        if not os.environ.get("DISPLAY"):
            return None
        try:
            from engine.tools.desktop import x11

            return getattr(x11, name)(*args)
        except Exception:
            return None

    def held(self):
        return self._call("held")

    def release_held(self):
        return self._call("release_held")

    def pointer(self):
        return self._call("pointer")

    def focused_window(self):
        return self._call("focused_window")


@dataclass
class Executor:
    mode: str = desktop_modes.DIRECT
    scope_apps: frozenset = frozenset()
    run: Callable[..., Awaitable[tuple[int, str]]] = _xdotool
    launch: Callable[[list[str]], Awaitable[tuple[int, str]]] = _launch
    reader: object = None             # targets.ReaderClient (sync .call): reads back, element actions
    resolver: object = None           # targets.Resolver: what a window holds, before and after
    x11: object = field(default_factory=_X11)
    direct_write: bool = True         # direct mode types through the element's text interface when it has one
    clock: Callable[[], float] = time.perf_counter
    inputs: int = 0
    held_modifiers: list = field(default_factory=list)
    log: list = field(default_factory=list)

    # ---- the guard before any input
    def _guard(self, kind: str, via: str = desktop_modes.VIA_INPUT, app: str = "") -> None:
        if desktop_modes.sends_input(kind) and not desktop_modes.executes(self.mode):
            raise NotInMode(desktop_modes.NOT_IN_GUIDE if self.mode == desktop_modes.GUIDE
                            else desktop_modes.NOT_IN_SIMULATION)
        why = desktop_modes.refusal(self.mode, kind, via, app, self.scope_apps)
        if why:
            raise NotInMode(why)
        from engine.tools.desktop.backends import input_refusal

        refusal = input_refusal()
        if refusal:
            raise InputRefused(refusal)

    async def _send(self, *args: str, timeout_s: float = ACTION_TIMEOUT_S) -> tuple[int, str]:
        self.inputs += 1
        return await self.run(*args, timeout_s=timeout_s)

    def _done(self, outcome: Outcome, started: float, inputs_before: int) -> Outcome:
        outcome.ms = round((self.clock() - started) * 1000, 3)
        outcome.inputs = self.inputs - inputs_before
        self.log.append(outcome)
        return outcome

    # ---- what the screen holds, for the verification
    async def _read(self, located) -> dict:
        if self.reader is None or not getattr(located, "element", None):
            return {}
        return await asyncio.to_thread(self.reader.call, {"op": "read", **located.element})

    async def _digest(self, title: str = "") -> str:
        """A digest of what a window shows through its accessibility (its elements' roles, names, texts, states)."""
        resolver = self.resolver
        if resolver is None:
            return ""

        def read() -> str:
            resolver.observe()
            windows = resolver._atspi_windows()
            chosen = [window for window in windows if not title or window.get("title") == title]
            nodes = [resolver._dump(window) for window in chosen[:4]]
            return hashlib.sha256(json.dumps(nodes, sort_keys=True, default=str).encode()).hexdigest()[:16] \
                if any(nodes) else ""
        try:
            return await asyncio.to_thread(read)
        except Exception:
            return ""

    async def _released(self) -> tuple:
        """Keys or buttons still down after an action are released now (and said)."""
        held = await asyncio.to_thread(self.x11.held)
        if not held or (not held[0] and not held[1]):
            return ()
        released = await asyncio.to_thread(self.x11.release_held)
        return tuple(released or held)

    @staticmethod
    def _window(located) -> str:
        return getattr(getattr(located, "target", None), "window", "") if located is not None else ""

    async def _pointer_action(self, kind: str, argv: list[str], located=None, timeout_s: float = ACTION_TIMEOUT_S,
                              verify_point: tuple | None = None) -> Outcome:
        started, before_inputs = self.clock(), self.inputs
        self._guard(kind, app=getattr(getattr(located, "target", None), "app", ""))
        title = self._window(located)
        before = await self._digest(title)
        code, output = await self._send(*argv, timeout_s=timeout_s)
        if code != 0:
            return self._done(Outcome(False, kind, output.strip()[:300]), started, before_inputs)
        released = await self._released()
        outcome = Outcome(True, kind, released=released)
        if verify_point is not None:
            where = await asyncio.to_thread(self.x11.pointer)
            outcome.verified = where == tuple(verify_point)
            outcome.consequence = f"the pointer is at {where}" if where else "unverified: the pointer cannot be read"
        else:
            after = await self._digest(title)
            state = await self._read(located) if located is not None else {}
            if "focused" in (state.get("states") or ()) and getattr(located, "editable", False):
                outcome.verified, outcome.consequence = True, f"the focus is in {located.target.name or located.target.role}"
            elif before and after and before != after:
                outcome.verified, outcome.consequence = True, "the window changed"
            elif before and after:
                outcome.consequence = "unverified: no visible change in the window's accessible state"
            else:
                outcome.consequence = "unverified: the window exposes no accessible state"
        if released:
            outcome.consequence += f"; held inputs released afterwards: {len(released[0])} keys, {len(released[1])} buttons"
        return self._done(outcome, started, before_inputs)

    # ---- the pointer
    async def click(self, x: int, y: int, button: str = "left", count: int = 1, located=None) -> Outcome:
        kind = {"left": "click", "right": "right_click", "middle": "middle_click"}.get(button, "click")
        if count == 2 and kind == "click":
            kind = "double_click"
        return await self._pointer_action(kind, ["mousemove", str(x), str(y), "click", "--repeat", str(max(1, count)),
                                                 BUTTONS.get(button, "1")], located)

    async def hover(self, x: int, y: int) -> Outcome:
        return await self._pointer_action("hover", ["mousemove", "--sync", str(x), str(y)], verify_point=(x, y))

    async def scroll(self, x: int, y: int, direction: str = "down", clicks: int = 3, located=None) -> Outcome:
        if direction not in SCROLL_BUTTONS:
            raise ValueError(f"scroll direction: one of {', '.join(SCROLL_BUTTONS)}")
        return await self._pointer_action("scroll", ["mousemove", str(x), str(y), "click", "--repeat",
                                                     str(max(1, clicks)), SCROLL_BUTTONS[direction]], located)

    async def drag(self, x1: int, y1: int, x2: int, y2: int, located=None, steps: int = DRAG_STEPS,
                   button: str = "left") -> Outcome:
        """Press, move in steps (toolkits need motion past their drag threshold), release: ONE program."""
        number = BUTTONS.get(button, "1")
        argv = ["mousemove", str(x1), str(y1), "mousedown", number]
        steps = max(2, steps)
        for index in range(1, steps + 1):
            argv += ["sleep", str(DRAG_STEP_S), "mousemove", str(round(x1 + (x2 - x1) * index / steps)),
                     str(round(y1 + (y2 - y1) * index / steps))]
        argv += ["mouseup", number]
        return await self._pointer_action("drag", argv, located)

    # ---- the keyboard
    async def keys(self, combo: str, located=None) -> Outcome:
        return await self._pointer_action("key", ["key", "--", combo], located)

    async def verb(self, name: str, located=None) -> Outcome:
        """Tabs, menus, zoom, selection, find, back / forward / reload, undo, save: their keys (VERBS)."""
        if name not in VERBS:
            raise ValueError(f"unknown verb {name!r}: one of {', '.join(sorted(VERBS))}")
        return await self.keys(VERBS[name], located)

    async def with_modifiers(self, modifiers: tuple[str, ...], action: Callable[[], Awaitable[Outcome]]) -> Outcome:
        """Modifiers held for one action (shift+click, ctrl+drag): ALWAYS released, even when it fails or is stopped."""
        wanted = [name for name in modifiers if name in MODIFIERS]
        self._guard("key")
        try:
            for name in wanted:
                self.held_modifiers.append(name)
                await self._send("keydown", name)
            return await action()
        finally:
            await asyncio.shield(self.release_all())

    async def release_all(self) -> tuple:
        """Every modifier this executor holds, then anything the X server still holds."""
        while self.held_modifiers:
            name = self.held_modifiers.pop()
            try:
                await self.run("keyup", name, timeout_s=5.0)
            except Exception:                              # the X server gone: the next check releases
                pass
        return await self._released()

    async def type_text(self, text: str, located=None, app: str = "") -> Outcome:
        """The element's own text interface when it has one (read back), else xdotool in chunks."""
        started, before_inputs = self.clock(), self.inputs
        element = located is not None and getattr(located, "element", None) and getattr(located, "editable", False)
        if self.mode == desktop_modes.BACKGROUND or (element and self.direct_write and self.reader is not None):
            if not element or self.reader is None:
                raise NotInMode(desktop_modes.NOT_IN_BACKGROUND.format(why="the field takes no text through its "
                                                                       "accessibility"))
            return await self._element_text(located, text, insert=True, started=started, before_inputs=before_inputs)
        program = app or getattr(getattr(located, "target", None), "app", "")
        self._guard("type", app=program)
        from engine.tools.desktop.backends import input_refusal, xdotool_segments

        delay = TYPE_DELAYS.get(program.lower(), DEFAULT_TYPE_DELAY_MS) if program else DEFAULT_TYPE_DELAY_MS
        delay = max(1, int(delay))                         # never a blanket zero
        for kind, value in xdotool_segments(text):
            parts = [value[index:index + CHUNK_CHARS] for index in range(0, len(value), CHUNK_CHARS)] \
                if kind == "type" else [value]
            for part in parts:
                refusal = input_refusal()
                if refusal:                               # stopped between two chunks: nothing more is sent
                    raise InputRefused(refusal)
                argv = ["type", "--delay", str(delay), "--", part] if kind == "type" else ["key", "--", part]
                code, output = await self._send(*argv, timeout_s=ACTION_TIMEOUT_S + len(part) * delay / 1000)
                if code != 0:
                    return self._done(Outcome(False, "type", output.strip()[:300]), started, before_inputs)
        outcome = Outcome(True, "type", f"{len(text)} characters, {delay} ms each")
        state = await self._read(located) if located is not None else {}
        if state.get("ok"):
            outcome.verified = (state.get("text") or "").endswith(text) or text in (state.get("text") or "")
            outcome.consequence = "the text was read back" if outcome.verified else "the text read back differs"
            outcome.ok = outcome.verified
        else:
            outcome.consequence = "unverified: the field cannot be read back"
        outcome.released = await self._released()
        return self._done(outcome, started, before_inputs)

    # ---- an element's own action or text (background, and direct where it has one)
    async def _element_text(self, located, text: str, insert: bool, started: float, before_inputs: int) -> Outcome:
        self._guard("type", via=desktop_modes.VIA_ELEMENT if self.mode == desktop_modes.BACKGROUND else "input",
                    app=located.target.app)
        before = await self._read(located)
        self.inputs += 1
        answer = await asyncio.to_thread(self.reader.call, {"op": "act", **located.element,
                                                            "kind": "insert" if insert else "text", "text": text})
        if not answer.get("ok"):
            return self._done(Outcome(False, "type", str(answer.get("detail") or answer.get("error") or
                                                         "the program did not take the text")), started, before_inputs)
        after = await self._read(located)
        previous, now = before.get("text") or "", after.get("text") or ""
        expected = (previous[:answer["offset"]] + text + previous[answer["offset"]:]
                    if insert and isinstance(answer.get("offset"), int) else text)
        verified = bool(after.get("ok")) and now == expected
        outcome = Outcome(verified, "type", f"{len(text)} characters through the element's text interface",
                          verified, "the text was read back" if verified else
                          f"the text read back differs ({len(now)} characters, {len(expected)} expected)")
        return self._done(outcome, started, before_inputs)

    async def element_click(self, located) -> Outcome:
        """The element's own action (press, click, activate...): never the pointer, the keyboard or the focus."""
        started, before_inputs = self.clock(), self.inputs
        self._guard("click", via=desktop_modes.VIA_ELEMENT, app=located.target.app)
        action = located.click_action
        if not action or self.reader is None:
            raise NotInMode(desktop_modes.NOT_IN_BACKGROUND.format(why=f"\"{located.target.name}\" has no "
                                                                   "accessible action"))
        before = await self._digest(located.target.window)
        self.inputs += 1
        answer = await asyncio.to_thread(self.reader.call, {"op": "act", **located.element, "kind": "action",
                                                            "action": action})
        if not answer.get("ok"):
            return self._done(Outcome(False, "click", str(answer.get("detail") or answer.get("error"))), started,
                              before_inputs)
        after = await self._digest(located.target.window)
        changed = bool(before and after and before != after)
        return self._done(Outcome(True, "click", f"its action {action}", changed,
                                  "the window changed" if changed else "unverified: no visible change in the "
                                  "window's accessible state"), started, before_inputs)

    async def element_type(self, located, text: str, replace_all: bool = False) -> Outcome:
        started, before_inputs = self.clock(), self.inputs
        if not getattr(located, "editable", False) or self.reader is None:
            raise NotInMode(desktop_modes.NOT_IN_BACKGROUND.format(why="the field takes no text through its "
                                                                   "accessibility"))
        return await self._element_text(located, text, not replace_all, started, before_inputs)

    # ---- windows and apps
    async def _window_id(self, title: str) -> str:
        code, output = await self.run("search", "--name", f"^{_regex(title)}$", timeout_s=5.0)
        ids = [line for line in output.split() if line.isdigit()] if code == 0 else []
        if len(ids) != 1:
            raise LookupError(f"{len(ids)} windows are titled \"{title}\": one is needed")
        return ids[0]

    async def list_windows(self) -> Outcome:
        """The visible windows' titles (reading: no input)."""
        started, before_inputs = self.clock(), self.inputs
        code, output = await self.run("search", "--onlyvisible", "--name", ".", timeout_s=5.0)
        titles = []
        for window in (output.split() if code == 0 else [])[:50]:
            name_code, name = await self.run("getwindowname", window, timeout_s=5.0)
            if name_code == 0 and name.strip():
                titles.append(name.strip())
        return self._done(Outcome(True, "read", "\n".join(titles), True, f"{len(titles)} windows"), started,
                          before_inputs)

    async def focus_window(self, title: str) -> Outcome:
        started, before_inputs = self.clock(), self.inputs
        self._guard("focus_window")
        window = await self._window_id(title)
        code, output = await self._send("windowactivate", "--sync", window, timeout_s=5.0)
        if code != 0:                                      # no window manager: the focus alone
            code, output = await self._send("windowfocus", "--sync", window, timeout_s=5.0)
        focused = await asyncio.to_thread(self.x11.focused_window)
        verified = bool(focused) and getattr(focused, "title", "") == title
        return self._done(Outcome(code == 0, "focus_window", output.strip()[:200], verified,
                                  f"the focus is in \"{getattr(focused, 'title', '')}\"" if focused
                                  else "unverified: the focus cannot be read"), started, before_inputs)

    async def _geometry(self, window: str) -> tuple[int, int, int, int] | None:
        code, output = await self.run("getwindowgeometry", "--shell", window, timeout_s=5.0)
        values = dict(line.split("=", 1) for line in output.splitlines() if "=" in line) if code == 0 else {}
        try:
            return int(values["X"]), int(values["Y"]), int(values["WIDTH"]), int(values["HEIGHT"])
        except (KeyError, ValueError):
            return None

    async def move_window(self, title: str, x: int, y: int) -> Outcome:
        started, before_inputs = self.clock(), self.inputs
        self._guard("move_window")
        window = await self._window_id(title)
        code, output = await self._send("windowmove", "--sync", window, str(x), str(y), timeout_s=5.0)
        box = await self._geometry(window)
        return self._done(Outcome(code == 0, "move_window", output.strip()[:200], bool(box) and box[:2] == (x, y),
                                  f"the window is at {box[:2]}" if box else "unverified"), started, before_inputs)

    async def resize_window(self, title: str, width: int, height: int) -> Outcome:
        started, before_inputs = self.clock(), self.inputs
        self._guard("resize_window")
        window = await self._window_id(title)
        code, output = await self._send("windowsize", "--sync", window, str(width), str(height), timeout_s=5.0)
        box = await self._geometry(window)
        return self._done(Outcome(code == 0, "resize_window", output.strip()[:200],
                                  bool(box) and box[2:] == (width, height),
                                  f"the window measures {box[2:]}" if box else "unverified"), started, before_inputs)

    async def minimise_window(self, title: str) -> Outcome:
        started, before_inputs = self.clock(), self.inputs
        self._guard("minimise_window")
        window = await self._window_id(title)
        code, output = await self._send("windowminimize", "--sync", window, timeout_s=5.0)
        listed = await self.run("search", "--onlyvisible", "--name", f"^{_regex(title)}$", timeout_s=5.0)
        hidden = window not in listed[1].split()
        return self._done(Outcome(code == 0, "minimise_window", output.strip()[:200], hidden,
                                  "the window is no longer visible" if hidden else "unverified: still visible (a "
                                  "window manager is needed to minimise)"), started, before_inputs)

    async def open_app(self, name: str, language: str = "") -> Outcome:
        """By its desktop entry's name, localised names included ("Calcolatrice" finds the calculator)."""
        started, before_inputs = self.clock(), self.inputs
        self._guard("open_app")
        entry = desktop_entry(name, language)
        if entry is None:
            return self._done(Outcome(False, "open_app", f"no installed app is named \"{name}\""), started,
                              before_inputs)
        self.inputs += 1
        code, output = await self.launch(["gtk-launch", entry])
        return self._done(Outcome(code == 0, "open_app", f"{entry}: {output}", False,
                                  "unverified until its window appears (wait_window)"), started, before_inputs)

    async def open_folder(self, path: str) -> Outcome:
        started, before_inputs = self.clock(), self.inputs
        folder = Path(path).expanduser()
        if not folder.is_dir():
            return self._done(Outcome(False, "open_folder", f"{folder} is not a folder"), started, before_inputs)
        self._guard("open_folder")
        self.inputs += 1
        code, output = await self.launch(["xdg-open", str(folder)])
        return self._done(Outcome(code == 0, "open_folder", output, False, "unverified until its window appears"),
                          started, before_inputs)

    async def open_file(self, path: str) -> Outcome:
        """A file in its default app (the chat's open_path in direct mode)."""
        started, before_inputs = self.clock(), self.inputs
        file = Path(path).expanduser()
        if not file.is_file():
            return self._done(Outcome(False, "open_file", f"{file} is not a file"), started, before_inputs)
        self._guard("open_file")
        self.inputs += 1
        code, output = await self.launch(["xdg-open", str(file)])
        return self._done(Outcome(code == 0, "open_file", output, False, "unverified until its window appears"),
                          started, before_inputs)

    async def open_url(self, url: str) -> Outcome:
        started, before_inputs = self.clock(), self.inputs
        if urllib.parse.urlsplit(url).scheme.lower() not in WEB_SCHEMES:
            return self._done(Outcome(False, "open_url", "only http and https addresses are opened"), started,
                              before_inputs)
        self._guard("open_url")
        self.inputs += 1
        code, output = await self.launch(["xdg-open", url])
        return self._done(Outcome(code == 0, "open_url", output, False, "unverified until its window appears"),
                          started, before_inputs)

    async def mail_draft(self, subject: str, body: str) -> Outcome:
        """A draft with subject and body only: no recipient, never sent (the owner adds one and sends it)."""
        started, before_inputs = self.clock(), self.inputs
        self._guard("mail_draft")
        address = "mailto:?" + urllib.parse.urlencode({"subject": subject, "body": body},
                                                      quote_via=urllib.parse.quote)
        self.inputs += 1
        code, output = await self.launch(["xdg-open", address])
        return self._done(Outcome(code == 0, "mail_draft", output, False, "unverified until its window appears"),
                          started, before_inputs)

    # ---- waits and state (no input)
    async def wait_until(self, check: Callable[[], object], timeout_s: float = 10.0, what: str = "the state") -> Outcome:
        """Polls `check` every 50 ms until it holds (never a fixed sleep)."""
        started, before_inputs = self.clock(), self.inputs
        deadline = time.monotonic() + max(0.0, timeout_s)
        while True:
            value = check()
            if asyncio.iscoroutine(value):
                value = await value
            if value:
                return self._done(Outcome(True, "wait", f"{what} after {round((self.clock() - started) * 1000)} ms",
                                          True, str(value)[:200]), started, before_inputs)
            if time.monotonic() >= deadline:
                return self._done(Outcome(False, "wait", f"{what} did not happen within {timeout_s:g} s"), started,
                                  before_inputs)
            await asyncio.sleep(WAIT_EVERY_S)

    async def wait_text(self, located, contains: str = "", changed_from: str | None = None,
                        timeout_s: float = 10.0) -> Outcome:
        async def check():
            state = await self._read(located)
            text = state.get("text") or ""
            if changed_from is not None:
                return state.get("ok") and text != changed_from and text
            return state.get("ok") and contains in text and text
        return await self.wait_until(check, timeout_s, "the text changed")

    async def wait_window(self, title: str, timeout_s: float = 10.0) -> Outcome:
        async def check():
            code, output = await self.run("search", "--onlyvisible", "--name", f"^{_regex(title)}$", timeout_s=5.0)
            return code == 0 and output.split()
        return await self.wait_until(check, timeout_s, f"the window \"{title}\" appeared")

    async def read(self, located) -> Outcome:
        started, before_inputs = self.clock(), self.inputs
        state = await self._read(located)
        if not state.get("ok"):
            return self._done(Outcome(False, "read", str(state.get("detail") or "cannot be read")), started,
                              before_inputs)
        return self._done(Outcome(True, "read", state.get("text") or "", True,
                                  f"states: {', '.join(state.get('states') or [])}"), started, before_inputs)


def _regex(title: str) -> str:
    import re

    return re.escape(title)


def _data_dirs() -> list[Path]:
    home = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    rest = (os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":")
    return [home] + [Path(item) for item in rest if item]


def desktop_entry(name: str, language: str = "", folders: list[Path] | None = None) -> str | None:
    """The desktop entry id of an installed app by its name, generic name or localised name (None: none, or
    several that cannot be told apart)."""
    wanted = " ".join(name.split()).casefold()
    language = (language or os.environ.get("LANG", "")).split(".")[0]
    found: list[str] = []
    for folder in folders if folders is not None else _data_dirs():
        applications = folder / "applications"
        if not applications.is_dir():
            continue
        for path in sorted(applications.glob("*.desktop")):
            parser = configparser.RawConfigParser(strict=False, interpolation=None)
            parser.optionxform = str
            try:
                parser.read(path, encoding="utf-8")
                entry = parser["Desktop Entry"]
            except (configparser.Error, KeyError, UnicodeDecodeError):
                continue
            if entry.get("NoDisplay", "").lower() == "true" or entry.get("Type", "Application") != "Application":
                continue
            names = {entry.get("Name", ""), entry.get("GenericName", "")}
            for key, value in entry.items():
                if key.startswith(("Name[", "GenericName[")) and (not language or language.split("_")[0] in key):
                    names.add(value)
            if wanted in {" ".join(item.split()).casefold() for item in names if item}:
                if path.stem not in found:
                    found.append(path.stem)
    return found[0] if len(found) == 1 else None

