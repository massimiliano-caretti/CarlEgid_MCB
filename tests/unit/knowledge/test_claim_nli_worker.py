"""
The NLI stage's worker (engine/knowledge/claim_nli.py, knowledge.claim_nli): a helper process in another environment,
started at its first request, one JSON line per batched request, stopped when idle or released, ended with the engine.
A missing environment, model or library, a helper that cannot start, hangs or dies skips the stage with its reason,
never an error. Offline: a tiny fake helper run by this interpreter; the last test reads the real model when it is on
this computer (skipped otherwise).
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.knowledge import claim_nli, claim_support
from engine.knowledge.claim_nli import NliUnavailable, NliWorker

FAKE_HELPER = """
import json, sys, time
mode = {mode!r}
with open({starts!r}, "a") as starts:
    starts.write("x")
if mode == "broken":
    print('@@RESULT {{"ready": false, "error": "OSError: weights not readable"}}', flush=True)
    sys.exit(0)
print('noise from a library')
print('@@RESULT {{"ready": true, "labels": ["entailment", "neutral", "contradiction"]}}', flush=True)
for line in sys.stdin:
    pairs = json.loads(line)["pairs"]
    if mode == "hang":
        time.sleep(30)
    probs = [[0.0, 0.1, 0.9] if "Nordic" in hypothesis else [0.9, 0.1, 0.0] for premise, hypothesis in pairs]
    print('@@RESULT ' + json.dumps({{"ok": True, "probs": probs, "seconds": 0.01}}), flush=True)
"""


def _model(tmp_path: Path) -> Path:
    folder = tmp_path / "nli-model"
    folder.mkdir(exist_ok=True)
    for name in ("config.json", "model.safetensors", "tokenizer.json"):
        (folder / name).write_text("{}", encoding="utf-8")
    return folder


def _worker(tmp_path: Path, mode: str = "ok", idle_s: float = 0) -> tuple[NliWorker, Path]:
    starts = tmp_path / f"starts-{mode}.txt"
    helper = tmp_path / f"helper-{mode}.py"
    helper.write_text(FAKE_HELPER.format(mode=mode, starts=str(starts)), encoding="utf-8")
    worker = NliWorker(Path(sys.executable), _model(tmp_path), helper=helper, idle_s=idle_s)
    worker._missing = ""                         # this interpreter has no torch: the import check is the next test's
    return worker, starts


def test_the_worker_starts_at_its_first_request_and_answers_every_pair_in_order(tmp_path):
    worker, starts = _worker(tmp_path)
    assert not worker.running and not starts.exists()                 # nothing before the first request
    try:
        probs = worker.score([("p", "approved by Giulia Martini"), ("p", "approved by Nordic Paper")])
        assert probs == [[0.9, 0.1, 0.0], [0.0, 0.1, 0.9]] and worker.running
        assert worker.score([("p", "a third claim")]) == [[0.9, 0.1, 0.0]]
        assert starts.read_text() == "x"                              # loaded once, reused
        assert worker.release() == 1 and not worker.running           # Settings > release
    finally:
        worker.kill()


def test_a_broken_or_hanging_helper_is_a_reason_never_a_crash(tmp_path, monkeypatch):
    broken, starts = _worker(tmp_path, "broken")
    with pytest.raises(NliUnavailable, match="weights not readable"):
        broken.score([("p", "h")])
    with pytest.raises(NliUnavailable, match="weights not readable"):  # not started again for START_RETRY_S
        broken.score([("p", "h")])
    assert starts.read_text() == "x"
    hanging, _ = _worker(tmp_path, "hang")
    monkeypatch.setattr(claim_nli, "request_timeout", lambda pairs: 1.0)
    with pytest.raises(NliUnavailable, match="did not answer within 1 s"):
        hanging.score([("p", "h")])
    assert not hanging.running                                        # stopped: a late answer would desynchronise


def test_the_idle_timer_stops_the_worker_and_the_engine_stop_kills_it(tmp_path):
    worker, _ = _worker(tmp_path, idle_s=0.3)
    worker.score([("p", "h")])
    process = worker._process
    process.wait(timeout=10)                                          # the idle timer released it
    assert not worker.running
    other, _ = _worker(tmp_path)
    other.score([("p", "h")])
    claim_nli._WORKERS[("test", "kill")] = other
    try:
        assert claim_nli.stop_workers() >= 1
        other._process.wait(timeout=10)
    finally:
        claim_nli._WORKERS.pop(("test", "kill"), None)


def test_a_missing_environment_model_or_library_is_said_once_and_skips_the_stage(tmp_path, monkeypatch):
    settings = SimpleNamespace(knowledge=SimpleNamespace(claim_nli=True, claim_nli_python=str(tmp_path / "no-python"),
                                                         claim_nli_model=""),
                               paths=SimpleNamespace(models_dir=str(tmp_path)))
    worker, reason = claim_nli.worker_for(settings)
    assert worker is None and "environment is missing" in reason
    assert claim_nli.model_path(settings) == tmp_path / claim_nli.MODEL_FOLDER        # under the models folder
    settings.knowledge.claim_nli_python = sys.executable
    worker, reason = claim_nli.worker_for(settings)
    assert worker is None and "NLI model is not on this computer" in reason
    settings.knowledge.claim_nli_model = str(_model(tmp_path))
    worker, reason = claim_nli.worker_for(settings)                   # this interpreter has no torch / transformers
    assert worker is None and "torch or transformers is not installed" in reason
    claim_nli._WORKERS.clear()


def test_the_stage_records_why_it_was_skipped_and_flags_nothing(tmp_path):
    class Unavailable:
        def score(self, pairs):
            raise NliUnavailable("the NLI worker has exited")

    views, _ = claim_support.views_of(["The finance manager, Giulia Martini, approves invoices above 1,000 EUR."])
    found, status = asyncio.run(claim_nli.check_claims([(0, "Invoices above 1,000 euros need Nordic Paper.")], views,
                                                       Unavailable()))
    assert found == {} and status == "skipped: the NLI worker has exited"


# --------------------------------------------------------------------------- #
# The real model (skipped when it is not on this computer)
# --------------------------------------------------------------------------- #

REAL_MODEL = Path.home() / "00_MODELLI_LLM" / claim_nli.MODEL_FOLDER


@pytest.mark.skipif(not (REAL_MODEL / "config.json").is_file() or not claim_nli.DEFAULT_PYTHON.exists(),
                    reason="the NLI model or the carlegid_media environment is not on this computer")
def test_the_real_model_tells_a_swapped_name_from_the_true_one():
    worker = NliWorker(claim_nli.DEFAULT_PYTHON, REAL_MODEL)
    if worker.missing():
        pytest.skip(worker.missing())
    premise = "Every invoice above 1,000 EUR needs the approval of the finance manager, Giulia Martini."
    try:
        true, swapped, italian = worker.score([
            (premise, "Invoices above 1,000 euros need the approval of the finance manager, Giulia Martini."),
            (premise, "Invoices above 1,000 euros need the approval of the finance manager, Nordic Paper."),
            ("La caldaia è revisionata dal tecnico Marco Rossi.", "The boiler is serviced by Andrea Bianchi.")])
    finally:
        worker.kill()
    assert claim_nli.judge([true], true) is None
    assert claim_nli.judge([swapped], swapped) == claim_nli.CONTRADICTED
    assert claim_nli.judge([italian], italian) == claim_nli.CONTRADICTED       # multilingual: an Italian excerpt
