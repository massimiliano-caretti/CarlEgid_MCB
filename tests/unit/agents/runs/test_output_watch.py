"""
The streaming watch of an output (engine/agents/runs/output_watch.py, T18): lines matching `on` become events, the
`until` line ends it, so do the process's exit and the timeout; read by offset (only the new bytes, a file from its
end, a truncated file again from 0), capped notes (distinct lines, identical lines counted, lines already told only
counted), a flood of matches ends it, stop drops what was not told.
"""

from __future__ import annotations

import asyncio
import re

from engine.agents.runs import output_watch as ow
from engine.agents.runs.output_watch import OutputWatch, compile_pattern


def fast(monkeypatch):
    monkeypatch.setattr(ow, "FIRST_DELAY_S", 0.01)
    monkeypatch.setattr(ow, "MAX_DELAY_S", 0.02)


def append(path, text):
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(text)


async def until_events(watch, seconds=3.0):
    deadline = asyncio.get_running_loop().time() + seconds
    while not watch.has_events() and asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(0.01)


def test_matching_lines_are_events_and_until_ends_the_watch(tmp_path, monkeypatch):
    fast(monkeypatch)
    log = tmp_path / "server.log"
    log.write_text("booting\n")
    reports = []

    async def scenario():
        watch = OutputWatch("watch:server", log, on=re.compile("warn"), until=re.compile("ready"), from_start=True)
        watch.on_events = lambda: reports.append(watch.note())
        running = asyncio.create_task(watch.run())
        await asyncio.sleep(0.05)
        assert not watch.has_events()                       # "booting" matches nothing
        append(log, "warn: slow disk\n\x1b[32mready\x1b[0m on :8000\nafter the end\n")
        return await asyncio.wait_for(running, 3), watch

    code, watch = asyncio.run(scenario())
    assert code == 0 and watch.ended == ow.END_UNTIL
    note = watch.take_note()
    assert note.startswith("[Watch] 'watch:server' (on /warn/, until /ready/): 2 new matching lines: ")
    assert "warn: slow disk | ready on :8000" in note and "after the end" not in note    # ANSI colours removed
    assert "Watch ended: the until pattern matched" in note and str(log) in note
    assert reports and not watch.has_events() and watch.note() == ""                     # told once


def test_a_file_is_read_from_its_end_by_offset_and_a_truncation_restarts_it(tmp_path, monkeypatch):
    fast(monkeypatch)
    log = tmp_path / "app.log"
    log.write_text("error: old line\n" * 50)

    async def scenario():
        watch = OutputWatch("watch:app.log", log, on=re.compile("error"), timeout_s=10)
        assert watch.offset == log.stat().st_size                  # only what is written from now on
        running = asyncio.create_task(watch.run())
        append(log, "error: new one\n")
        await until_events(watch)
        first = watch.take_note()
        offset = watch.offset
        log.write_text("error: after rotation\n")                  # smaller than the offset: read from 0
        await until_events(watch)
        second = watch.take_note()
        watch.stop()
        return await asyncio.wait_for(running, 3), first, second, offset

    code, first, second, offset = asyncio.run(scenario())
    assert code is None                                            # stopped
    assert "1 new matching line: error: new one" in first and "old line" not in first and "still watching" in first
    assert offset == 50 * len("error: old line\n") + len("error: new one\n")
    assert "error: after rotation" in second


def test_the_process_exit_ends_the_watch_with_its_last_unfinished_line(tmp_path, monkeypatch):
    fast(monkeypatch)
    log = tmp_path / "build.log"
    log.write_text("compiling\nerror: missing foo.h")             # no newline at the end
    state = {"code": None}

    async def scenario():
        watch = OutputWatch("watch:build", log, on=re.compile("error"), until=re.compile("done"), from_start=True,
                            returncode=lambda: state["code"])
        running = asyncio.create_task(watch.run())
        await asyncio.sleep(0.05)
        state["code"] = 2
        return await asyncio.wait_for(running, 3), watch.take_note()

    code, note = asyncio.run(scenario())
    assert code == 1                                               # ended before `until`
    assert "error: missing foo.h" in note and "Watch ended: the process exited (code 2)" in note


def test_a_process_stopped_on_purpose_ends_it_silently(tmp_path, monkeypatch):
    fast(monkeypatch)
    log = tmp_path / "server.log"
    log.write_text("")

    async def scenario():
        watch = OutputWatch("watch:server", log, until=re.compile("ready"), from_start=True,
                            returncode=lambda: -15, source_stopped=lambda: True)
        return await asyncio.wait_for(watch.run(), 3), watch

    code, watch = asyncio.run(scenario())
    assert code is None and not watch.has_events()


def test_timeout_ends_it(tmp_path, monkeypatch):
    fast(monkeypatch)
    log = tmp_path / "x.log"
    log.write_text("")

    async def scenario():
        watch = OutputWatch("watch:x", log, until=re.compile("never"), from_start=True)
        watch.timeout_s = 0.1
        return await asyncio.wait_for(watch.run(), 3), watch.take_note()

    code, note = asyncio.run(scenario())
    assert code == 1 and "Watch ended: timed out after 0 s" in note


def test_caps_dedup_repeats_and_flood(tmp_path, monkeypatch):
    fast(monkeypatch)
    monkeypatch.setattr(ow, "MAX_EVENTS", 40)
    log = tmp_path / "noisy.log"
    log.write_text("")
    watch = OutputWatch("watch:noisy", log, on=re.compile("GET"), from_start=True)
    append(log, "GET /health 200\n" * 5 + "".join(f"GET /page/{n} 200\n" for n in range(12)) + "x" * 900 + " GET\n")
    watch._read_new()
    note = watch.take_note()
    assert "18 new matching lines: GET /health 200 (x5) | GET /page/0 200" in note
    assert "(+6 more not shown)" in note                           # NOTE_LINES distinct lines shown
    assert note.count(" | ") == ow.NOTE_LINES - 1 and len(note) < 2000
    append(log, "GET /health 200\n" * 3)                           # told already: counted, no new event
    watch._read_new()
    assert not watch.has_events() and watch._repeats == 3
    append(log, "".join(f"GET /other/{n}\n" for n in range(30)))     # 21 matched so far: the 40th ends it
    watch._read_new()
    assert watch.ended == ow.END_FLOOD and "narrow the pattern" in watch.take_note()


def test_patterns_are_checked():
    assert compile_pattern("") is None and compile_pattern("re(a|b)dy").search("ready")
    for bad in ("(", "x" * (ow.MAX_PATTERN_CHARS + 1)):
        try:
            compile_pattern(bad)
        except ValueError:
            continue
        raise AssertionError(bad)


def test_a_deleted_chat_ends_its_watches(tmp_path, monkeypatch):
    from engine.agents.runs.background_registry import KIND_WATCH, STOPPED, BackgroundTaskRegistry

    fast(monkeypatch)
    log = tmp_path / "app.log"
    log.write_text("")

    async def scenario():
        registry = BackgroundTaskRegistry()
        watch = OutputWatch("watch:app.log", log, on=re.compile("x"))
        task = registry.register("c", KIND_WATCH, watch.label, notify_on_exit=False, wait=watch.run, events=watch)
        await asyncio.sleep(0.03)
        registry.forget("c")
        await asyncio.sleep(0.05)
        return task, watch, registry

    task, watch, registry = asyncio.run(scenario())
    assert task.status == STOPPED and watch.stopped and registry.tasks("c") == [] and not registry._watchers
