"""
carlegid-deskd live (docs/DESKD.md), in the desktop bench's PRIVATE Xvfb with the GTK 4 fixture app (never the
owner's display): accented capitals, symbols and newlines typed exactly; a stop during a long typing acknowledged
with nothing held; a capture, then UNCHANGED while nothing moves; "the owner" (a second master device) taking over
releases everything and pauses the helper; a fresh helper's first inputs are its own while another program's XTest is
foreign; and the DESK-00 deskd arm passing frozen tasks. Skipped cleanly without
Xvfb / xdotool / a GTK 4 Python, or without Rust's cargo (the build is the crate's own, offline, from Cargo.lock).
"""

from __future__ import annotations

import asyncio
import json
import os
import time

import pytest

from tests.support.script_folders import add_script_folders

add_script_folders("bench")

import desktop_bench  # noqa: E402
import desktop_bench_display  # noqa: E402
import desktop_deskd_rig as rig  # noqa: E402
from engine.tools.desktop import deskd_proto as proto  # noqa: E402
from engine.tools.desktop.deskd_client import DeskdClient, Frame, Unchanged  # noqa: E402

MISSING = desktop_bench_display.missing()


@pytest.fixture(scope="module")
def built():
    if MISSING:
        pytest.skip("no Xvfb / xdotool / GTK 4 Python here")
    helper, rig_binary, why = rig.build()
    if helper is None:
        pytest.skip(why)
    return helper, rig_binary


def test_typing_stop_capture_and_takeover_in_a_private_display(built):
    helper, rig_binary = built
    owner_display = os.environ.get("DISPLAY")
    text = "Perché È così? ÀÈÌÒÙ ç ñ ß €5 @casa #ok\nRiga due, ll ss zz."

    async def scenario():
        async with rig.Desk(helper, rig_binary) as desk:
            assert desk.display.display != owner_display
            client = desk.client
            await desk.focus_editor()
            typed = await client.type_text(text)
            exact = await desk.settled("editor", text, 10.0)
            await desk.clear()
            call = asyncio.create_task(client.type_text("Lorem ipsum dolor sit amet. " * 70))
            await asyncio.sleep(0.005)
            ack = client.stop()
            stopped = await call
            held = desk.rig.keys_down(rig.XTEST_KEYBOARD) + desk.rig.keys_down(rig.XTEST_POINTER)
            await asyncio.sleep(0.3)
            frame = await client.capture(force=True)
            await client.frame_done(frame)
            again = await client.capture()
            owner = rig.Rig(rig_binary, desk.display)
            try:
                owner("add-master", "owner")
                await desk.clear()
                call = asyncio.create_task(client.type_text("Lorem ipsum dolor sit amet. " * 70))
                await asyncio.sleep(0.005)
                owner("key", 50)
                took = await asyncio.to_thread(lambda: rig_wait(lambda: client.events.takeovers))
                refused = await call
                after = desk.rig.keys_down(rig.XTEST_KEYBOARD)
                paused = await client.keys("a")
            finally:
                owner.close()
            return typed, exact, ack, stopped, held, frame, again, took, refused, after, paused
    typed, exact, ack, stopped, held, frame, again, took, refused, after, paused = asyncio.run(scenario())
    assert typed.ok and exact, "the text must read back exactly (capitals, symbols, newline)"
    assert not ack.fallback and ack.done_ns >= ack.received_ns > 0 and held == []
    assert stopped.status in (proto.STOPPED, proto.OK)
    assert isinstance(frame, Frame) and (frame.width, frame.height) == (1920, 1080)
    assert isinstance(again, Unchanged), "nothing moved: UNCHANGED, no grab"
    assert took and took[0].kind == "key" and after == [] and refused.status in (proto.STOPPED, proto.OK)
    assert paused.status == proto.PAUSED, "a takeover pauses the helper until the owner resumes it"
    assert os.environ.get("DISPLAY") == owner_display


def test_a_fresh_helpers_first_inputs_are_its_own_and_another_programs_xtest_is_not(built, tmp_path, monkeypatch):
    """The 2026-12-21 "foreign XTest" refusals (docs/DESKD.md §8): the first action of a fresh helper, sent at once
    after HELLO, was processed before the monitor's raw events were selected, so its echo never came. Here: 30 fresh
    helpers clicked and typed at once, no takeover and no trace line; then another program's XTest on the helper's
    own master is still foreign, the helper pauses, and the trace (CARLEGID_DESKD_TRACE) records it. The same rule
    under full CPU load and the owner's devices: the crate's live tests (cargo test, src/live_tests.rs)."""
    helper, rig_binary = built
    trace = tmp_path / "trace.jsonl"
    monkeypatch.setenv("CARLEGID_DESKD_TRACE", str(trace))

    async def scenario():
        with desktop_bench_display.PrivateDisplay() as display:
            def start():
                display.assert_private()
                return DeskdClient.start(helper, display=display.display, ring=(1920, 1080))
            fresh = []
            for index in range(30):
                client = await asyncio.to_thread(start)
                try:
                    clicked = await client.click(100 + index, 100)
                    typed = await client.type_text("abc")
                    await asyncio.sleep(0.01)
                    fresh.append((clicked.ok, typed.ok, len(client.events.takeovers)))
                finally:
                    await asyncio.to_thread(client.close)
            quiet = trace.read_text(encoding="utf-8") if trace.exists() else ""
            client = await asyncio.to_thread(start)
            other = rig.Rig(rig_binary, display)            # XTest on the helper's own master pair
            try:
                await client.click(50, 50)
                other("key", 38)
                took = await asyncio.to_thread(lambda: rig_wait(lambda: client.events.takeovers))
                refused = await client.keys("a")
            finally:
                other.close()
                await asyncio.to_thread(client.close)
            return fresh, quiet, took, refused
    fresh, quiet, took, refused = asyncio.run(scenario())
    assert fresh == [(True, True, 0)] * 30, fresh
    assert quiet == "", "no trace line: nothing of ours was called foreign"
    assert took and took[0].kind == "foreign_xtest" and took[0].source == rig.XTEST_KEYBOARD
    assert took[0].done_ns >= took[0].seen_ns and took[0].done_ns - took[0].seen_ns < 50_000_000
    assert refused.status == proto.PAUSED
    line = json.loads(trace.read_text(encoding="utf-8").splitlines()[-1])
    assert line["trace"] == "foreign_xtest" and line["source"] == rig.XTEST_KEYBOARD and line["detail"] == 38


def rig_wait(predicate, timeout_s: float = 2.0):
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if predicate():
            return predicate()
        time.sleep(0.002)
    return predicate()


def test_the_deskd_arm_passes_frozen_tasks_in_its_private_display(built):
    tasks = [task for task in desktop_bench.load_tasks()[0]["tasks"] if task["id"] in ("S1", "E1", "E3", "D1")]
    done, desk, _extra = asyncio.run(desktop_bench.run_bench("xvfb", "dev", 1, tasks, arm="deskd"))
    assert {task.task_id: task.success for task in done} == {"S1": True, "E1": True, "E3": True, "D1": True}, \
        {task.task_id: task.failure for task in done}
    assert desk.session is None and not desk.display.folder.exists()
