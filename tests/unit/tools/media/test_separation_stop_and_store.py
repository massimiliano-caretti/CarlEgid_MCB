"""
separate_audio (engine/tools/media/separation.py) when it is stopped and what it leaves in the data folder:

  - a separation stopped outside a model's turn (the Media studio's job, a scheduled call) ends its program at once
    and leaves no folder, with its own ProcessScope alone (called directly here) and nested in invoke_tool's
    (tests/unit/agents/loop/test_cancellable_processes.py): the program would otherwise run on for up to an hour on
    the CPU or the GPU, with nobody waiting for it;
  - the file that remembers who saw the licence warning is in a store the backups know.

A real (tiny) program stands for the helper: no model, no GPU.
"""

from __future__ import annotations

import asyncio
import contextlib
import sys
import threading

import pytest

from engine.core.platform import processes
from engine.tools.media import separation
from engine.tools.media.separation import SeparateAudioTool
from tests.unit.tools.media.test_separation_tool import _context, _settings, song  # noqa: F401 (song: a fixture)

PROGRAM_S = 90             # how long the stand-in program would run when nobody stops it
STOPPED_WITHIN_S = 30      # generous: a loaded machine; far below PROGRAM_S


def test_a_separation_stopped_outside_a_models_turn_ends_its_program(tmp_path, monkeypatch, song):  # noqa: F811
    context = _context(tmp_path, _settings(tmp_path))
    started, ended = threading.Event(), threading.Event()

    def runner(command):                       # what SeparateAudioTool._runner returns: processes.run of the helper
        started.set()
        try:
            return processes.run([sys.executable, "-c", f"import time; time.sleep({PROGRAM_S})"],
                                 capture_output=True, text=True, timeout=PROGRAM_S * 3)
        finally:
            ended.set()

    async def cpu(services, model):
        return "cpu", contextlib.nullcontext()

    monkeypatch.setattr(separation, "choose_device", cpu)
    monkeypatch.setattr(SeparateAudioTool, "_runner", staticmethod(lambda *args: runner))
    outputs = context.workspace / "outputs"
    outputs.mkdir(parents=True)
    assert processes.current_scope() is None   # the tool alone: its own scope is the only one

    async def stop_it() -> bool:
        job = asyncio.create_task(SeparateAudioTool().run({"file": str(song)}, context))
        assert await asyncio.to_thread(started.wait, 30)
        await asyncio.sleep(0.3)               # the program is starting or running
        job.cancel()
        with pytest.raises(asyncio.CancelledError):
            await job
        return await asyncio.to_thread(ended.wait, STOPPED_WITHIN_S)

    assert asyncio.run(stop_it()), "the separation program ran on after its job was stopped"
    assert list(outputs.iterdir()) == []       # and its new folder went with it


def test_the_licence_marker_is_in_a_store_the_backups_know(tmp_path):
    from engine.maintenance import backup_manifest

    settings = _settings(tmp_path)
    assert separation.first_licence_notice(settings, "anna") and not separation.first_licence_notice(settings, "anna")
    written = sorted(path.name for path in (tmp_path / "data").iterdir())
    assert written == ["audio_separation"]
    store = backup_manifest.BY_NAME.get(written[0])
    assert store is not None, "data/audio_separation is not classified in engine/maintenance/backup_manifest.py"
    assert store.policy == backup_manifest.INCLUDE
