"""Whether another Python has a worker's modules: looked up, never imported, and a slow answer is not a "no"."""

import subprocess
import sys

import pytest

from engine.assistant.speech import kokoro_voice
from engine.core.platform import python_modules
from engine.core.platform.python_modules import missing_modules
from engine.knowledge import claim_nli, granite_docling


def test_the_modules_are_looked_up_and_never_imported(tmp_path, monkeypatch):
    (tmp_path / "carlegid_probe_there.py").write_text(f"open({str(tmp_path / 'imported')!r}, 'w').write('x')\n")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    assert missing_modules(sys.executable, "json", "carlegid_probe_there") == ()
    assert missing_modules(sys.executable, "json", "carlegid_probe_absent") == ("carlegid_probe_absent",)
    assert not (tmp_path / "imported").exists()


def test_an_interpreter_that_cannot_run_is_an_error_not_an_answer(tmp_path):
    with pytest.raises(OSError):
        missing_modules(tmp_path / "no_python", "json")
    broken = tmp_path / "python"
    broken.write_text("#!/bin/sh\necho broken environment >&2\nexit 3\n")
    broken.chmod(0o755)
    with pytest.raises(OSError, match="broken environment"):
        missing_modules(broken, "json")


def _kokoro(tmp_path):
    return kokoro_voice.KokoroWorker(sys.executable)


def _nli(tmp_path):
    for name in (*claim_nli.MODEL_FILES, claim_nli.WEIGHT_FILES[0], claim_nli.TOKENIZER_FILES[0]):
        (tmp_path / name).write_text("{}")
    return claim_nli.NliWorker(sys.executable, tmp_path)


def _granite(tmp_path):
    (tmp_path / "config.json").write_text("{}")
    return granite_docling.GraniteDoclingWorker(sys.executable, tmp_path)


@pytest.mark.parametrize("module, build, ready", [
    (kokoro_voice, _kokoro, lambda worker: worker.installed),
    (claim_nli, _nli, lambda worker: not worker.missing()),
    (granite_docling, _granite, lambda worker: not worker.missing()),
], ids=["kokoro", "nli", "granite"])
def test_a_busy_computer_does_not_make_a_worker_missing_until_the_next_start(tmp_path, monkeypatch, module, build,
                                                                              ready):
    worker, asked = build(tmp_path), []

    def slow_once(python, *modules, **_):
        asked.append(modules)
        if len(asked) == 1:
            raise subprocess.TimeoutExpired(str(python), python_modules.LOOKUP_TIMEOUT_S)
        return ()

    monkeypatch.setattr(module, "missing_modules", slow_once)
    assert not ready(worker)                       # not known now
    assert ready(worker) and ready(worker)         # asked again, then remembered
    assert len(asked) == 2


def test_a_module_that_is_not_there_is_remembered(tmp_path, monkeypatch):
    asked = []
    monkeypatch.setattr(kokoro_voice, "missing_modules", lambda python, *modules: asked.append(1) or modules)
    worker = _kokoro(tmp_path)
    assert not worker.installed and not worker.installed and len(asked) == 1
