"""
`carlegid train | export | list-checkpoints` (integrations/cli/carlegid_cli/training.py): every command goes to the
running engine's Training routes with the same consent (428 first, then confirm only with --yes or a typed y) and
nothing starts without it; an engine that does not answer is refused, never started. A FAKE engine client only:
no network, no GPU, no training.
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(PROJECT_ROOT / "integrations" / "cli"))

from carlegid_cli import app  # noqa: E402
from carlegid_cli.client import EngineError  # noqa: E402
from carlegid_cli.training import hyperparameters  # noqa: E402

FIELDS = [{"name": "learning_rate", "kind": "number"}, {"name": "lora_alpha", "kind": "integer"},
          {"name": "use_dora", "kind": "boolean"}, {"name": "target_modules", "kind": "modules"}]
STATE = {"runs": [{"handle": "ft_new", "status": "running", "step": 40, "total_steps": 100, "loss": 1.23456,
                   "checkpoints": ["checkpoint-20", "checkpoint-40"], "latest_checkpoint": "checkpoint-40"},
                  {"handle": "ft_old", "status": "finished", "step": 100, "total_steps": 100, "loss": 0.5,
                   "checkpoints": []}],
         "active": "ft_new", "queue": [{"id": "q_1", "state": "waiting", "name": "second"}], "queue_running": True}
CHECKPOINTS = {"operation": "checkpoints", "handle": "ft_old", "best": "checkpoint-80", "best_reason": "",
               "checkpoints": [{"name": "checkpoint-80", "step": 80, "train_loss": 0.6, "eval_loss": 0.7, "size_mb": 30,
                                "time": "t"}, {"name": "final", "step": 100, "train_loss": 0.5, "eval_loss": 0.75,
                                               "size_mb": 30, "time": "t"}],
               "export": {"quantize": ["Q4_K_M", "Q8_0"]}}


class FakeEngine:
    """The Training routes as the engine answers them; every call recorded."""

    def __init__(self, *, down: bool = False, busy: bool = False, status: int = 0):
        self.calls: list[tuple[str, str, object]] = []
        self.down, self.busy, self.status = down, busy, status
        self.timeout = 30.0
        self.base_url = "http://127.0.0.1:1"

    def _check(self):
        if self.down:
            raise EngineError(0, "CarlEgid engine not reachable")
        if self.status:
            raise EngineError(self.status, "This feature is reserved for the owner of CarlEgid")

    def get(self, path):
        self.calls.append(("GET", path, None))
        self._check()
        if path == "/api/training/state":
            return STATE
        if path.endswith("/checkpoints"):
            return CHECKPOINTS
        if path == "/api/training/catalog":
            return {"models": [{"name": "base", "path": "/m/base"}], "datasets": [], "configs": [], "fields": FIELDS}
        if path.startswith("/api/training/config/"):
            return {"args": {"rank": 8, "name": "saved"}}
        raise AssertionError(path)

    def post(self, path, body=None):
        self.calls.append(("POST", path, body))
        self._check()
        if path == "/api/training/config/parse":
            return {"args": {"rank": 4, "epochs": 1, "base_model": "/from/config", "data": "/from/config/data"}}
        if path == "/api/training/plan":
            return {"operation": "plan", "plan": {"method": "qlora"}}
        if (path == "/api/training/start" or path.endswith("/resume") or (path.endswith("/export") and body.get("run"))) \
                and not body.get("confirm"):
            raise EngineError(428, "confirm first: a LoRA run on the GPU, about 2 h")
        if path == "/api/training/start":
            return {"queued": {"id": "q_9"}} if self.busy else {"started": {"operation": "start", "handle": "ft_a"}}
        if path.endswith("/export"):
            return {"operation": "export", "route": body.get("route", "adapter"), "commands": ["ollama create x"],
                    "ran": bool(body.get("run"))}
        return {"operation": path.rsplit("/", 1)[-1]}

    def posts(self, path):
        return [body for method, called, body in self.calls if method == "POST" and called == path]


@pytest.fixture
def engine(monkeypatch):
    fake = FakeEngine()
    monkeypatch.setattr(app, "EngineClient", lambda *args, **kwargs: fake)
    return fake


def run(*argv, prompter=None):
    out, err = io.StringIO(), io.StringIO()
    code = app.main([*argv, "--engine", "http://127.0.0.1:1"], stdin=io.StringIO(), stdout=out, stderr=err,
                    prompter=prompter)
    return code, out.getvalue(), err.getvalue()


# --------------------------------------------------------------------------- #
# train
# --------------------------------------------------------------------------- #

def test_start_with_yes_asks_the_engine_then_confirms(engine, tmp_path):
    code, out, err = run("train", "--base-model", str(tmp_path), "--data", str(tmp_path), "--rank", "8", "--yes")
    assert code == 0 and "Started." in out and "about 2 h" in err
    first, second = engine.posts("/api/training/start")
    assert first["confirm"] is False and second["confirm"] is True
    assert second["args"] == {"base_model": str(tmp_path.resolve()), "data": str(tmp_path.resolve()), "rank": 8}


def test_start_refused_at_the_prompt_starts_nothing(engine, tmp_path):
    asked = []
    code, _, err = run("train", "--base-model", str(tmp_path), "--data", str(tmp_path),
                       prompter=lambda question: asked.append(question) or "n")
    assert code == 2 and asked and "nothing was started" in err
    assert [body["confirm"] for body in engine.posts("/api/training/start")] == [False]


def test_start_without_a_terminal_and_without_yes_starts_nothing(engine, tmp_path):
    code, _, err = run("train", "--base-model", str(tmp_path), "--data", str(tmp_path))
    assert code == 2 and "--yes" in err
    assert len(engine.posts("/api/training/start")) == 1


def test_a_busy_gpu_queues_the_run(engine, tmp_path):
    engine.busy = True
    code, out, _ = run("train", "--base-model", str(tmp_path), "--data", str(tmp_path), prompter=lambda q: "y")
    assert code == 0 and "Queued as q_9" in out


def test_start_needs_model_and_data(engine):
    code, _, err = run("train", "--yes")
    assert code == 2 and "--base-model" in err and not engine.posts("/api/training/start")


def test_engine_not_running_is_refused_and_nothing_is_started(engine, tmp_path):
    engine.down = True
    code, _, err = run("train", "--base-model", str(tmp_path), "--data", str(tmp_path), "--yes")
    assert code == 1 and "carlegid start" in err and "second engine" in err


def test_a_non_owner_gets_the_engines_refusal(engine):
    engine.status = 403
    code, _, err = run("list-checkpoints")
    assert code == 1 and "reserved for the owner" in err


def test_config_file_then_flags_then_set(engine, tmp_path):
    config = tmp_path / "run.yaml"
    config.write_text("rank: 4\n", encoding="utf-8")
    code, _, _ = run("train", "--config", str(config), "--epochs", "3", "--set", "learning_rate=1e-4",
                     "--set", "target_modules=q_proj,v_proj", "--yes")
    assert code == 0
    args = engine.posts("/api/training/start")[-1]["args"]
    assert args == {"rank": 4, "epochs": 3, "base_model": "/from/config", "data": "/from/config/data",
                    "learning_rate": 1e-4, "target_modules": ["q_proj", "v_proj"]}
    assert engine.posts("/api/training/config/parse")[0]["text"] == "rank: 4\n"


def test_a_saved_configuration_by_name(engine, tmp_path):
    run("train", "--config", "saved", "--plan")
    assert ("GET", "/api/training/config/saved", None) in engine.calls
    assert engine.posts("/api/training/plan") == [{"args": {"rank": 8, "name": "saved"}}]


def test_hyperparameters_are_typed_by_the_engines_fields():
    assert hyperparameters(["lora_alpha=32", "use_dora=on"], FIELDS) == {"lora_alpha": 32, "use_dora": True}
    for wrong in (["nope=1"], ["lora_alpha=x"], ["use_dora=maybe"], ["learning_rate"]):
        with pytest.raises(ValueError):
            hyperparameters(wrong, FIELDS)


def test_a_wrong_set_is_an_error_before_anything_starts(engine, tmp_path):
    code, _, err = run("train", "--base-model", str(tmp_path), "--data", str(tmp_path), "--set", "nope=1", "--yes")
    assert code == 1 and "nope" in err and not engine.posts("/api/training/start")


def test_resume_and_stop(engine):
    code, _, _ = run("train", "--resume", "ft_old", "--yes")
    assert code == 0 and [b["confirm"] for b in engine.posts("/api/training/runs/ft_old/resume")] == [False, True]
    code, out, _ = run("train", "--stop", "ft_new")
    assert code == 0 and engine.posts("/api/training/runs/ft_new/stop") and "operation" not in out


def test_catalog(engine):
    code, out, _ = run("train", "--catalog")
    assert code == 0 and "/m/base" in out and "learning_rate (number)" in out


# --------------------------------------------------------------------------- #
# export
# --------------------------------------------------------------------------- #

def test_export_without_run_only_plans(engine):
    code, out, _ = run("export", "ft_old", "--route", "merged", "--checkpoint", "best", "--quantize", "Q4_K_M")
    assert code == 0 and "ollama create x" in out
    (body,) = engine.posts("/api/training/runs/ft_old/export")
    assert body == {"route": "merged", "checkpoint": "best", "quantize": "Q4_K_M", "imatrix": False, "run": False}


def test_export_run_asks_first(engine):
    code, _, _ = run("export", "ft_old", "--run", prompter=lambda q: "yes")
    assert code == 0
    assert [b["confirm"] for b in engine.posts("/api/training/runs/ft_old/export")] == [False, True]
    code, _, _ = run("export", "ft_old", "--run", prompter=lambda q: "")
    assert code == 2


# --------------------------------------------------------------------------- #
# list-checkpoints
# --------------------------------------------------------------------------- #

def test_list_all_runs_and_the_queue(engine):
    code, out, _ = run("list-checkpoints")
    assert code == 0
    assert "ft_new *" in out and "40/100" in out and "1.235" in out and "checkpoint-40" in out
    assert "q_1" in out and "one run on the GPU" in out


def test_list_one_runs_checkpoints(engine):
    code, out, _ = run("list-checkpoints", "ft_old")
    assert code == 0 and "checkpoint-80 (best)" in out and "Q4_K_M, Q8_0" in out
    assert ("GET", "/api/training/runs/ft_old/checkpoints", None) in engine.calls


def test_json_prints_the_engines_answer(engine):
    code, out, _ = run("list-checkpoints", "--json")
    assert code == 0 and json.loads(out) == STATE


def test_a_handle_is_quoted_into_the_path(engine):
    run("list-checkpoints", "a/../b")
    assert ("GET", "/api/training/runs/a%2F..%2Fb/checkpoints", None) in engine.calls
