"""
The deskd arm of the desktop bench (DESK-00; `python scripts/bench/desktop_bench.py --mode xvfb --arm deskd`): the
same frozen tasks, fixtures, checker and private Xvfb as today's arm (desktop_bench_drivers.LiveDesk), with the
desktop agent ON and carlegid-deskd (docs/DESKD.md) carrying the input:

  - a real desktop session (session.py, DESK-02) is opened for every task, with the bench's own settings (data in a
    temporary folder), and deskd_route.start_for() spawns the helper for it, as the engine does
  - mouse_click / keyboard_type / keyboard_key are TODAY's tools, unchanged (control.py): their calls reach the helper
    through backends.py's hook, so the tools' own overhead is measured too
  - a drag (today's tools have none) is sent to the helper directly: the bench measures the helper's drag, no model-
    facing tool is added
  - a stopped typing is stopped as a turn is stopped: the tool call is cancelled, and the hook sends STOP to the
    helper before the call ends (stop_ack = the cancelled call returned)
  - the observation is the helper's capture (MIT-SHM into the shared ring; UNCHANGED when DAMAGE saw nothing, then
    the previous image is reused) encoded as take_screenshot's helper path encodes it (DESK-06, deskd_screenshot.py:
    frame_encode, JPEG by default; --frame-format png_mss = the PNG encoder of today's take_screenshot, mss.tools.to_png,
    as the runs before DESK-06); grab (at the engine and inside the helper) and encode are recorded apart

The helper binary is the crate's own release build (desktop_deskd_rig.build()); nothing is installed.
"""

from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path
from types import SimpleNamespace

from desktop_bench_drivers import STOP_WATCH_MS, LiveDesk

CHAT = "desk-bench"


class DeskdDesk(LiveDesk):
    ARM = "deskd"
    backend = "carlegid-deskd (XTest + MIT-SHM, through backends.py's hook)"

    def __init__(self, workspace: Path, helper: Path, slow_ms: int = 1500, frame_format: str = "jpeg"):
        super().__init__(workspace, slow_ms)
        self.frame_format = frame_format
        self.helper = helper
        self.session = None
        self.client = None
        self.png: Path | None = None
        self.observation_extra: dict = {}
        self.helper_events: list[dict] = []           # what each task's helper reported besides its answers
        self.task_index = -1
        self.settings = SimpleNamespace(
            desktop_agent=SimpleNamespace(enabled=True, session_minutes=30, claim_wait_s=0),
            paths=SimpleNamespace(data_dir=workspace / "data"))

    async def reset(self) -> None:
        self._end_session()
        self.task_index += 1
        await super().reset()
        from engine.tools.desktop import deskd_route, gate
        from engine.tools.desktop import session as desktop_session

        os.environ["CARLEGID_DESKD_BIN"] = str(self.helper)
        desktop_session.set_chat(CHAT, True)
        self.session = await desktop_session.open_session(
            self.settings, desktop_session.Requester(desktop_session.LOCAL_OWNER, CHAT),
            desktop_session.SessionScope(frozenset({"fixture"}), frozenset(gate.KINDS), 30))
        if not await deskd_route.start_for(self.session):
            raise RuntimeError(f"the helper did not start: {deskd_route.why_not(self.session.id)}")
        self.client = deskd_route.handle_for(self.session.id).client
        self.png = None

    def _end_session(self) -> None:
        if self.client is not None:
            events = self.client.events
            if events.takeovers or events.deadman or events.fallback_releases or self.client.dead:
                self.helper_events.append({
                    "task_index": self.task_index, "dead": self.client.dead,
                    "takeovers": [{"kind": t.kind, "source": t.source, "released": t.released} for t in events.takeovers],
                    "deadman": [list(d) for d in events.deadman],
                    "fallback_releases": [why for why, _start, _done in events.fallback_releases]})
        if self.session is not None:
            self.session.end(reason="the bench's task is over")   # its release hook stops and closes the helper
            self.session = None
            self.client = None

    def close(self) -> None:
        self._end_session()
        os.environ.pop("CARLEGID_DESKD_BIN", None)
        super().close()

    async def screenshot(self) -> tuple[bool, str, float, dict]:
        import mss.tools
        import numpy

        self.display.assert_private()
        self.vision.ms, self.vision.last = 0.0, {}
        started = time.monotonic_ns()
        result = await self.client.capture(force=self.png is None)
        grabbed = time.monotonic_ns()
        if hasattr(result, "slot") and self.frame_format != "png_mss":
            from engine.tools.desktop import frame_encode

            try:
                image = frame_encode.to_image(self.client.frame_view(result), result.width, result.height,
                                              result.stride)
            finally:
                await self.client.frame_done(result)
            self.png = frame_encode.save(image, Path(self.context.workspace) / "outputs" / "deskd_frame",
                                         self.frame_format)
            unchanged = False
        elif hasattr(result, "slot"):
            pixels = numpy.frombuffer(self.client.frame_view(result), dtype=numpy.uint8)
            rgb = pixels.reshape(result.height, result.stride // 4, 4)[:, :result.width, 2::-1].tobytes()
            del pixels
            await self.client.frame_done(result)
            self.png = Path(self.context.workspace) / "outputs" / "deskd_frame.png"
            self.png.parent.mkdir(parents=True, exist_ok=True)
            mss.tools.to_png(rgb, (result.width, result.height), output=str(self.png))
            unchanged = False
        elif self.png is not None:
            unchanged = True                              # DAMAGE saw nothing: the last image still holds
        else:
            return False, f"no frame: {result}", 0.0, {}
        encoded = time.monotonic_ns()
        self.observation_extra = {"grab_ms": round((grabbed - started) / 1e6, 3),
                                  "encode_ms": round((encoded - grabbed) / 1e6, 3), "unchanged": unchanged,
                                  "frame_format": self.frame_format}
        if not unchanged:
            self.observation_extra["helper_grab_ms"] = round(result.grab_us / 1000, 3)
        description = await self.vision.describe_path(self.png, "What does the screen show?")
        return True, description, self.vision.ms, self.vision.last

    async def drag(self, start: tuple[int, int], end: tuple[int, int]) -> tuple[bool, str]:
        self.display.assert_private()
        reply = await self.client.drag(start, end)
        return reply.ok, reply.describe()

    async def type_stopped(self, text: str, stop_after_ms: float, marks: dict) -> tuple[bool, str]:
        """Stopped as a turn is stopped: the tool call is cancelled; the hook sends STOP before the call ends."""
        call = asyncio.create_task(self._run("keyboard_type", {"text": text}))
        await asyncio.sleep(stop_after_ms / 1000)
        marks["stop_requested"] = marks["stop_shown"] = time.monotonic_ns()
        call.cancel()
        try:
            await call
            return True, "finished before the stop"
        except asyncio.CancelledError:
            pass
        marks["stop_ack"] = time.monotonic_ns()
        await asyncio.sleep(STOP_WATCH_MS / 1000)
        return False, "stopped"
