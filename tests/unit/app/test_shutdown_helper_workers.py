"""
The engine's stop and the helper workers of the optional engines (Parakeet speech-to-text, Granite-Docling): a
request in progress (a dense page on the CPU takes minutes, up to PAGE_TIMEOUT_S) kept its thread waiting, so the
engine could not end before its stop time (then killed), and the helper worked on for nobody after it. The stop
(engine/app/main.py, "helper workers") ends them at once: the waiting thread reads the end of the stream and returns
(a transcription does not start again on faster-whisper then: the engine is stopping).

Fake helpers only (the JSON-lines protocol of both workers): no model, no torch.
"""

from __future__ import annotations

import asyncio
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from engine.app import main
from engine.assistant.speech.parakeet_worker import ParakeetError, ParakeetWorker
from engine.assistant.speech.speech_to_text import SpeechToText
from engine.core.settings import SpeechSettings
from engine.knowledge import granite_docling
from engine.knowledge.granite_docling import GraniteDoclingError, GraniteDoclingWorker
from tests.unit.app.test_lifecycle_shutdown import _services
from tests.unit.assistant.speech.test_parakeet_stt import model_folder
from tests.unit.knowledge.test_granite_docling import _model

# Ready at once, then every request takes a minute (a long recording, a dense page)
SLOW_HELPER = """
import sys, time
print('@@RESULT {"ready": true, "device": "cpu"}', flush=True)
for line in sys.stdin:
    time.sleep(60)
    print('@@RESULT {"ok": true, "markdown": "late", "segments": []}', flush=True)
"""


def _helper(tmp_path: Path) -> Path:
    path = tmp_path / "slow_helper.py"
    path.write_text(SLOW_HELPER, encoding="utf-8")
    return path


def _in_progress(work, worker) -> tuple[threading.Thread, list[str]]:
    """Runs work() in a thread and returns once its request is with the helper; the errors it raised."""
    errors: list[str] = []

    def run() -> None:
        try:
            work()
        except (ParakeetError, GraniteDoclingError) as exc:
            errors.append(str(exc))

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and not (worker._process is not None and worker._lock.locked()):
        time.sleep(0.02)
    time.sleep(0.5)                                        # the helper is ready and holds the request
    return thread, errors


def test_the_stop_ends_a_parakeet_transcription_in_progress(tmp_path):
    worker = ParakeetWorker(Path(sys.executable), model_folder(tmp_path), helper=_helper(tmp_path), idle_s=0,
                            device="cpu", free_vram=lambda: None)
    stt = SpeechToText(SpeechSettings(stt_parakeet="fast"))
    assert stt.shutdown_parakeet() == 0                    # never started: nothing to end
    stt._parakeet = worker
    thread, errors = _in_progress(lambda: worker.transcribe(np.zeros(1600, dtype=np.float32)), worker)
    try:
        assert thread.is_alive() and worker.running
        assert stt.shutdown_parakeet() == 1
        thread.join(10)
        assert not thread.is_alive() and "exited" in errors[0] and not worker.running
    finally:
        worker.kill()


def test_after_the_stop_a_parakeet_failure_does_not_start_faster_whisper(monkeypatch, tmp_path):
    from tests.unit.assistant.speech.test_parakeet_stt import FakeWorker, stt_with

    class Ended(FakeWorker):
        def kill(self) -> int:
            return 1

    stt = stt_with(monkeypatch, tmp_path, Ended(fail=True), stt_parakeet="fast")
    assert stt.transcribe(b"x") == "small"                 # while the engine runs: faster-whisper reads it instead
    stt.shutdown_parakeet()
    with pytest.raises(ParakeetError):                     # the engine is stopping: no second, slower run
        stt.transcribe(b"x")


def test_the_stop_ends_a_granite_page_in_progress(tmp_path, monkeypatch):
    worker = GraniteDoclingWorker(Path(sys.executable), _model(tmp_path), _helper(tmp_path), device="cpu", idle_s=0)
    worker._missing = ""                                   # skip the import check
    monkeypatch.setattr(granite_docling, "_WORKERS", {("python", "model", "cpu", 4096): worker})
    thread, errors = _in_progress(lambda: worker.page_markdown(tmp_path / "page.png"), worker)
    try:
        assert thread.is_alive()
        assert granite_docling.stop_workers() == 1
        thread.join(10)
        assert not thread.is_alive() and "exited" in errors[0]
        assert granite_docling.stop_workers() == 0         # nothing left running
    finally:
        worker.kill()


def test_the_engine_stop_ends_the_helper_workers_that_were_started(tmp_path, monkeypatch):
    ended: list[str] = []
    services = _services(tmp_path, [])
    services.stt = SimpleNamespace(shutdown_parakeet=lambda: ended.append("parakeet"))
    monkeypatch.setitem(sys.modules, "engine.knowledge.granite_docling",
                        SimpleNamespace(stop_workers=lambda: ended.append("granite")))
    asyncio.run(main.shutdown_services(services, None))
    assert ended == ["parakeet", "granite"]


def test_the_engine_stop_imports_nothing_for_workers_never_used(tmp_path, monkeypatch):
    monkeypatch.delitem(sys.modules, "engine.knowledge.granite_docling")
    services = _services(tmp_path, [])                     # no speech service either (a profile without the voice)
    asyncio.run(main.shutdown_services(services, None))
    assert "engine.knowledge.granite_docling" not in sys.modules
