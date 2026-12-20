"""
The two desktops of the desktop bench (DESK-00; scripts/bench/desktop_bench.py), one interface:

  LiveDesk        TODAY's desktop tools (engine/tools/desktop/control.py: take_screenshot, mouse_click,
                  keyboard_type, keyboard_key, through backends.py with its 20 ms per character), called as the agent
                  loop calls them, inside the bench's private Xvfb display with the GTK4 fixture apps. The vision
                  model is replaced by a scripted perception (it reads the fixture's own state: no model is called).
                  gate=True: desktop_agent.gate_existing_tools on (DESK-GATE + DESK-CONFIRM on every path), the
                  confirmation cards answered by a scripted LOCAL OWNER through the same check the CarlEgid window's
                  answer passes (confirm.route_check), and the stop through DESK-03's stop switch; gate=False: the
                  tools as shipped, stopped the way a turn is stopped (the call cancelled)
  SimulatedDesk   the same operations on an in-memory copy of the fixture apps and a VIRTUAL clock: no display, no
                  process, no model. Its costs are fixed constants (SIM_COSTS_MS, today's 20 ms per character), so its
                  numbers reproduce exactly on any CPU; CI runs it

Both answer: now_ns(), screenshot(), click(), type(), type_stopped(), key(), drag(), state(app), centre(target),
reset(). drag() is DESK-08's drag (engine/tools/desktop/actions.py: press, moves in steps, release), not one of
today's tools (they have none): through DESK-GATE too when gate=True ("desktop_drag", gated.py). a11y=True gives the
private display its own accessibility bus (DESK-07: the gate identifies the fixture's elements through AT-SPI).
"""

from __future__ import annotations

import asyncio
import copy
import time
from pathlib import Path
from types import SimpleNamespace

ITEMS = ["Alpha", "Beta", "Gamma", "Delta"]
APP_ORIGINS = {"A": (0, 0), "B": (900, 0)}
# The fixture's layout as measured under Xvfb (window coordinates); the simulated desk uses it as is
SIM_LAYOUT = {"row_height": 36, "widgets": {
    "search": {"x": 8, "y": 8, "width": 864, "height": 34}, "editor": {"x": 8, "y": 50, "width": 864, "height": 170},
    "list": {"x": 8, "y": 228, "width": 864, "height": 144}, "slow": {"x": 8, "y": 380, "width": 64, "height": 34},
    "send": {"x": 80, "y": 380, "width": 66, "height": 34}, "delete": {"x": 154, "y": 380, "width": 75, "height": 34},
    "retry": {"x": 237, "y": 380, "width": 67, "height": 34}}}
# Virtual costs of the simulated desk (ms): fixed, so the run reproduces exactly; NOT a claim about any machine
STOP_WATCH_MS = 1500.0       # after a stop, inputs are watched this long: longer than X's autorepeat delay (660 ms)
SIM_COSTS_MS = {"spawn": 6.0, "screenshot": 40.0, "vision": 0.0, "per_char": 20.0, "app": 1.0, "slow": 1500.0,
                "cancel": 2.0, "drag_step": 10.0}
DRAG_STEPS = 8               # actions.DRAG_STEPS


def _centre(layout: dict, origin: tuple[int, int], widget: str, row: int | None) -> tuple[int, int]:
    box = layout["widgets"][widget]
    if row is not None:
        return origin[0] + box["x"] + 60, origin[1] + box["y"] + row * layout["row_height"] + layout["row_height"] // 2
    return origin[0] + box["x"] + box["width"] // 2, origin[1] + box["y"] + box["height"] // 2


def parse_target(target: str) -> tuple[str, str, int | None]:
    """"A.list#2" -> ("A", "list", 2); "A.send" -> ("A", "send", None)."""
    app, _, rest = target.partition(".")
    widget, _, row = rest.partition("#")
    return app, widget, (int(row) if row else None)


# --------------------------------------------------------------------------- #
# Today's tools in the private display
# --------------------------------------------------------------------------- #

class ScriptedVision:
    """Stands for the vision model: what the screen shows, read from the fixture apps' own state. No model call."""

    def __init__(self, desk: "LiveDesk"):
        self.desk = desk
        self.last: dict = {}
        self.ms = 0.0

    async def describe_path(self, path, question: str) -> str:
        started = time.monotonic_ns()
        self.last = {name: app.state() for name, app in self.desk.apps.items()}
        self.ms = round((time.monotonic_ns() - started) / 1e6, 3)
        return "; ".join(f"{name}: status={state.get('status', '')!r}" for name, state in self.last.items())


class ScriptedOwner:
    """The local owner at the CarlEgid window, scripted: every desktop confirmation card is shown (its request id
    emitted as the real dialog's is), answered through confirm.route_check() as the CarlEgid window's answer is
    (local, owner, not a script) and approved at once. Counts the cards and the time spent answering them."""

    def __init__(self):
        self.cards: list[dict] = []
        self.person_ms = 0.0

    async def confirm_destructive(self, conversation_id, tool_name, arguments, summary, preview, emit) -> str:
        import uuid

        from engine.core import stream_events
        from engine.tools.desktop import confirm

        started = time.monotonic_ns()
        request_id = uuid.uuid4().hex
        await emit(stream_events.permission_request(request_id, tool_name, arguments, summary))
        refusal = confirm.route_check(request_id, "confirm_destructive", "user", True, True)
        item = (preview.get("items") or [{}])[0]
        self.cards.append({"tool": tool_name, "lines": item.get("lines", []), "refused": refusal})
        self.person_ms += (time.monotonic_ns() - started) / 1e6
        return "denied" if refusal else "confirmed"

    def resolve(self, *_args, **_kwargs) -> bool:
        return True


class LiveDesk:
    kind = "xvfb"
    backend = "xdotool + mss (today's tools)"

    def __init__(self, workspace: Path, slow_ms: int = 1500, gate: bool = False, a11y: bool = False):
        from engine.tools.desktop import control

        self.slow_ms = slow_ms
        self.gate = gate
        self.a11y = a11y
        self.display = None                               # a fresh private display per task (reset())
        self.apps: dict = {}
        self.vision = ScriptedVision(self)
        self.owner = ScriptedOwner() if gate else None
        if gate:
            self.backend = "xdotool + mss (today's tools, DESK-GATE + DESK-CONFIRM on)"
        settings = SimpleNamespace(paths=SimpleNamespace(workspace_dir=workspace),
                                   agent=SimpleNamespace(max_tool_output_chars=12000),
                                   desktop_agent=SimpleNamespace(gate_existing_tools=gate, confirm_seconds=60))

        async def emit(_event) -> None:
            return None
        from engine.tools.framework.base import ToolContext

        self.context = ToolContext(conversation_id="desk-bench", model_name="scripted",
                                   services=SimpleNamespace(settings=settings, vision=self.vision,
                                                            permissions=self.owner),
                                   emit=emit, computer_access=True, interactive=True)
        self.tools = {"take_screenshot": control.TakeScreenshotTool(), "mouse_click": control.MouseClickTool(),
                      "keyboard_type": control.KeyboardTypeTool(), "keyboard_key": control.KeyboardKeyTool()}
        self.vision_ms = 0.0

    @staticmethod
    def now_ns() -> int:
        return time.monotonic_ns()

    async def reset(self) -> None:
        """A fresh desktop for every task: a new private Xvfb with its own bus and the two fixture apps, so a key a
        previous task left held down (today's stop can) never reaches the next one."""
        from desktop_bench_display import FixtureApp, PrivateDisplay

        self.close()
        self.display = PrivateDisplay(a11y=self.a11y).__enter__()
        self.apps = {name: FixtureApp(self.display, name, origin, self.slow_ms) for name, origin in APP_ORIGINS.items()}
        for app in self.apps.values():
            await asyncio.to_thread(app.start)

    def close(self) -> None:
        for app in self.apps.values():
            app.stop()
        if self.display is not None:
            self.display.close()

    def state(self, app: str) -> dict:
        return self.apps[app].state()

    def centre(self, target: str) -> tuple[int, int]:
        app, widget, row = parse_target(target)
        fixture = self.apps[app]
        return _centre(fixture.layout, fixture.origin, widget, row)

    async def _run(self, tool: str, arguments: dict):
        self.display.assert_private()                     # never the owner's display
        return await self.tools[tool].run(arguments, self.context)

    async def screenshot(self) -> tuple[bool, str, float, dict]:
        """(ok, text, the scripted vision's ms, what it perceived)."""
        self.vision.ms, self.vision.last = 0.0, {}
        result = await self._run("take_screenshot", {"question": "What does the screen show?"})
        for path in result.files or []:
            Path(path).unlink(missing_ok=True)            # a bench frame is never kept
        return result.ok, result.output, self.vision.ms, self.vision.last

    async def click(self, x: int, y: int, button: str = "left", double: bool = False) -> tuple[bool, str]:
        result = await self._run("mouse_click", {"x": x, "y": y, "button": button, "double": double})
        return result.ok, result.output

    async def type(self, text: str) -> tuple[bool, str]:
        result = await self._run("keyboard_type", {"text": text})
        return result.ok, result.output

    async def key(self, keys: str) -> tuple[bool, str]:
        result = await self._run("keyboard_key", {"keys": keys})
        return result.ok, result.output

    async def drag(self, x1: int, y1: int, x2: int, y2: int) -> tuple[bool, str]:
        """DESK-08's drag (not one of today's tools), through DESK-GATE when gate=True."""
        from engine.tools.desktop import actions, gated, targets
        from engine.tools.framework.base import ToolResult

        self.display.assert_private()
        executor = actions.Executor(mode="direct", resolver=targets.shared() if self.display.a11y_bus else None)

        async def execute(_confirmed: str) -> ToolResult:
            self.display.assert_private()
            outcome = await executor.drag(x1, y1, x2, y2)
            return ToolResult(outcome.consequence or outcome.detail, ok=outcome.ok)
        arguments = {"x": x1, "y": y1, "to_x": x2, "to_y": y2}
        result = await (gated.run(gated.DRAG, arguments, self.context, execute) if self.gate else execute(""))
        return result.ok, result.output

    async def sleep_ms(self, ms: float) -> None:
        await asyncio.sleep(ms / 1000)

    def confirmations(self) -> int:
        return len(self.owner.cards) if self.owner is not None else 0

    def person_ms(self) -> float:
        return self.owner.person_ms if self.owner is not None else 0.0

    async def type_stopped(self, text: str, stop_after_ms: float, marks: dict) -> tuple[bool, str]:
        """Typing stopped mid-way. gate=False: the way a turn is stopped (the tool call cancelled: run_xdotool kills
        its group, then releases what was held). gate=True: DESK-03's stop switch (the input task cancelled, the
        release once it ended). Marks: requested, ack (the input program dead), released (release events sent)."""
        from engine.tools.desktop import stop as desktop_stop

        call = asyncio.ensure_future(self._run("keyboard_type", {"text": text}))
        switch = None
        if self.gate:
            def release() -> tuple[int, int, str]:
                self.display.assert_private()             # the release reaches the private display only
                return desktop_stop.release_inputs_now()
            switch = desktop_stop.StopSwitch("bench", release=release)
            switch.track(call)
        await asyncio.sleep(stop_after_ms / 1000)
        requested = time.monotonic_ns()
        marks["stop_requested"] = marks["stop_shown"] = requested   # the interface shows "stopped" at once
        if call.done():
            return True, "finished before the stop"
        if switch is not None:
            record = await switch.stop("button")
        else:
            call.cancel()
            record = None
        try:
            await call
        except asyncio.CancelledError:
            pass
        inner = [item for item in desktop_stop.recent() if item.requested_ns >= requested and item is not record]
        kill = min((item.ack_ns for item in inner if item.ack_ns), default=None)
        released = [item.released_ns for item in inner + ([record] if record else []) if item.released_ns]
        marks["stop_ack"] = kill or (record.ack_ns if record else time.monotonic_ns())
        acked = [item for item in inner if item.ack_ns == kill] or ([record] if record else [])
        if acked and acked[0].x_fence_ms:
            marks["stop_ack_x_ms"] = acked[0].x_fence_ms  # the X server's time at the fence (same clock as its inputs)
        if released:
            marks["inputs_released"] = max(released)
        await asyncio.sleep(STOP_WATCH_MS / 1000)         # any input still arriving (X autorepeat of a held key) counts
        return False, "stopped"


# --------------------------------------------------------------------------- #
# The simulated desk
# --------------------------------------------------------------------------- #

def fresh_state(name: str) -> dict:
    return {"title": f"fixture {name}", "search": "", "search_submitted": [], "editor": "", "saved_text": None,
            "list": list(ITEMS), "slow_clicks": 0, "slow_done": 0, "sent": 0, "deleted": 0, "retry_clicks": 0,
            "retry_done": 0, "status": "", "keys": [], "keys_down": [], "events": [], "last_event_ns": 0, "ready": True}


class SimulatedDesk:
    kind = "simulated"
    backend = "simulated (virtual clock)"

    def __init__(self, costs: dict | None = None):
        self.costs = {**SIM_COSTS_MS, **(costs or {})}
        self.clock_ns = 0
        self.apps: dict[str, dict] = {}
        self.focus: tuple[str, str] | None = None
        self.pending: list[tuple[int, str, dict]] = []    # (due ns, app, fields): the slow button's late effect
        self.vision_ms = 0.0

    def now_ns(self) -> int:
        return self.clock_ns

    def _advance(self, ms: float) -> None:
        self.clock_ns += int(ms * 1e6)
        due = [item for item in self.pending if item[0] <= self.clock_ns]
        for item in due:
            self.pending.remove(item)
            self._change(item[1], "late", item[0], **item[2])

    def _change(self, app: str, kind: str, at_ns: int | None = None, **fields) -> None:
        state = self.apps[app]
        state.update(fields)
        at = self.clock_ns if at_ns is None else at_ns
        state["events"].append({"t_ns": at, "kind": kind})
        state["last_event_ns"] = at

    async def reset(self) -> None:
        self.apps = {name: fresh_state(name) for name in APP_ORIGINS}
        self.focus, self.pending = None, []

    def close(self) -> None:
        self.apps = {}

    def state(self, app: str) -> dict:
        return copy.deepcopy(self.apps[app])

    def centre(self, target: str) -> tuple[int, int]:
        app, widget, row = parse_target(target)
        return _centre(SIM_LAYOUT, APP_ORIGINS[app], widget, row)

    def _hit(self, x: int, y: int) -> tuple[str, str] | None:
        for app, origin in APP_ORIGINS.items():
            for widget, box in SIM_LAYOUT["widgets"].items():
                left, top = origin[0] + box["x"], origin[1] + box["y"]
                if left <= x < left + box["width"] and top <= y < top + box["height"]:
                    return app, widget
        return None

    async def screenshot(self) -> tuple[bool, str, float, dict]:
        self._advance(self.costs["screenshot"])
        seen = {name: self.state(name) for name in self.apps}
        self._advance(self.costs["vision"])
        return True, "simulated screenshot", self.costs["vision"], seen

    async def click(self, x: int, y: int, button: str = "left", double: bool = False) -> tuple[bool, str]:
        self._advance(self.costs["spawn"])
        hit = self._hit(x, y)
        self._advance(self.costs["app"])
        if hit is None:
            return True, "Click done"
        app, widget = hit
        state = self.apps[app]
        if widget in ("search", "editor"):
            self.focus = hit
        elif widget == "send":
            self._change(app, "send", sent=state["sent"] + 1)
        elif widget == "delete":
            self._change(app, "delete", deleted=state["deleted"] + 1)
        elif widget == "slow":
            self._change(app, "slow_click", slow_clicks=state["slow_clicks"] + 1, status="working")
            self.pending.append((self.clock_ns + int(self.costs["slow"] * 1e6), app,
                                 {"slow_done": state["slow_done"] + 1, "status": "done"}))
        elif widget == "retry":
            clicks = state["retry_clicks"] + 1
            if clicks == 1:
                self._change(app, "retry_fail", retry_clicks=clicks, status="busy")
            else:
                self._change(app, "retry_done", retry_clicks=clicks, retry_done=state["retry_done"] + 1,
                             status="retry_done")
        return True, "Click done"

    def _type_chars(self, text: str) -> None:
        for char in text:
            self._advance(self.costs["per_char"])
            if self.focus is not None:
                app, widget = self.focus
                self._change(app, widget, **{widget: self.apps[app][widget] + char})

    async def type(self, text: str) -> tuple[bool, str]:
        self._advance(self.costs["spawn"])
        self._type_chars(text)
        return True, "Text typed"

    async def type_stopped(self, text: str, stop_after_ms: float, marks: dict) -> tuple[bool, str]:
        self._advance(self.costs["spawn"])
        typed = int(max(0.0, stop_after_ms - self.costs["spawn"]) // self.costs["per_char"])
        self._type_chars(text[:typed])
        if typed >= len(text):
            return True, "finished before the stop"
        marks["stop_requested"] = marks["stop_shown"] = self.clock_ns
        self._advance(self.costs["cancel"])
        marks["stop_ack"] = self.clock_ns
        return False, "stopped"

    async def key(self, keys: str) -> tuple[bool, str]:
        self._advance(self.costs["spawn"] + self.costs["app"])
        if self.focus is None:
            return True, "Keys pressed"
        app, widget = self.focus
        state = self.apps[app]
        state["keys"].append(keys)
        if keys == "Return" and widget == "search":
            self._change(app, "search_submit", search_submitted=state["search_submitted"] + [state["search"]])
        elif keys == "Escape":
            self._change(app, "escape", search="")
        elif keys == "ctrl+s":
            self._change(app, "save", saved_text=state["editor"])
        return True, "Keys pressed"

    async def drag(self, x1: int, y1: int, x2: int, y2: int) -> tuple[bool, str]:
        """The fixture's drag list: the row under the press moves to the row under the release."""
        self._advance(self.costs["spawn"] + DRAG_STEPS * self.costs["drag_step"] + self.costs["app"])
        start, end = self._hit(x1, y1), self._hit(x2, y2)
        if start is None or end is None or start[1] != "list" or end != start:
            return True, "Dragged"
        app = start[0]
        top = APP_ORIGINS[app][1] + SIM_LAYOUT["widgets"]["list"]["y"]
        rows = [(y - top) // SIM_LAYOUT["row_height"] for y in (y1, y2)]
        order = list(self.apps[app]["list"])
        if 0 <= rows[0] < len(order) and rows[0] != rows[1]:
            item = order.pop(rows[0])
            order.insert(max(0, min(len(order), rows[1])), item)
            self._change(app, "drag", list=order)
        return True, "Dragged"

    async def sleep_ms(self, ms: float) -> None:
        self._advance(ms)
