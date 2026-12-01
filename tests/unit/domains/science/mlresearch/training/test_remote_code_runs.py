"""
UNS-23: the owner's approval of a base model's own code (security/model_scan/remote_code.py) reaches the training
worker and nothing else does. finetune_run start passes --trust-remote-code only for an active approval of the exact
repository + commit; train_lora.py checks it again and writes trust_remote_code into the worker's job (refused
otherwise); a resume and an export's merge turn it off when the approval was revoked meanwhile; the workers pass
trust_remote_code=True only when the job says so. No GPU, no model loaded.
"""

from __future__ import annotations

import importlib
import json
import shlex

from engine.security.model_scan import remote_code, remote_code_trusted
from tests.support.script_folders import add_script_folders
from tests.unit.coding.workspace.test_lora_training import FULL_ENV, gpu, make_model_folder
from tests.unit.domains.science.mlresearch.test_ml_train_lora import folders, lora, run, shells, start_args  # noqa: F401
from tests.unit.domains.science.mlresearch.test_mlresearch_agent import _context

add_script_folders("training")
trainer = importlib.import_module("train_lora")
lora_fit = importlib.import_module("lora_fit")
worker = importlib.import_module("lora_worker")
export = importlib.import_module("lora_export")
merge = importlib.import_module("lora_merge")

REPO, COMMIT = "acme/custom-lm", "c" * 40


def with_own_code(base) -> None:
    """The base asks for its own code (auto_map) and records where it came from (as a Hub download does)."""
    config = json.loads((base / "config.json").read_text())
    (base / "config.json").write_text(json.dumps({**config, "auto_map": {"AutoModelForCausalLM": "modeling.M"}}))
    remote_code.write_source(base, REPO, COMMIT, {})


def test_the_gate_without_the_scan_follows_the_approval(tmp_path):
    base = make_model_folder(tmp_path / "base", size=1000)
    approvals = tmp_path / "approvals"
    remote_code.approve(approvals, REPO, COMMIT)
    assert remote_code_trusted(base, approvals) is False               # no auto_map: its code is never asked for
    with_own_code(base)
    assert remote_code_trusted(base, approvals) is True
    assert remote_code_trusted(base, None) is False and remote_code_trusted(tmp_path / "nothing", approvals) is False
    remote_code.revoke(approvals, REPO, COMMIT)
    assert remote_code_trusted(base, approvals) is False


# --------------------------------------------------------------------------- #
# finetune_run start
# --------------------------------------------------------------------------- #

def _started_words(services, folders, shells, tmp_path, name: str) -> list[str]:  # noqa: F811
    started, _ = shells
    context, _ = _context(services, project_root=tmp_path)
    result = run(start_args(*folders, name=name), context)
    assert result.ok, result.output
    return shlex.split(started[-1]["command"])


def test_start_passes_the_flag_only_for_an_active_approval(services, lora, folders, shells, tmp_path):  # noqa: F811
    base, _ = folders
    with_own_code(base)
    approvals = services.settings.paths.data_dir / "model_hub"
    assert "--trust-remote-code" not in _started_words(services, folders, shells, tmp_path, "unapproved")
    remote_code.approve(approvals, REPO, COMMIT)
    assert "--trust-remote-code" in _started_words(services, folders, shells, tmp_path, "approved")
    remote_code.revoke(approvals, REPO, COMMIT)
    assert "--trust-remote-code" not in _started_words(services, folders, shells, tmp_path, "revoked")


def test_another_commit_of_the_same_repository_is_not_approved(services, lora, folders, shells, tmp_path):  # noqa: F811
    base, _ = folders
    with_own_code(base)
    remote_code.approve(services.settings.paths.data_dir / "model_hub", REPO, "d" * 40)
    assert "--trust-remote-code" not in _started_words(services, folders, shells, tmp_path, "other")


# --------------------------------------------------------------------------- #
# train_lora.py: the job the worker reads
# --------------------------------------------------------------------------- #

def _train(tmp_path, monkeypatch, *extra) -> tuple[int, list]:
    jobs = []
    monkeypatch.setattr(trainer, "supervise_run", lambda run_dir, job: jobs.append(job) or 0)
    monkeypatch.setattr(trainer, "sample_unread", lambda data: "")
    monkeypatch.setattr(lora_fit, "approvals_root", lambda settings: tmp_path / "approvals")
    base = tmp_path / "base"
    if not base.exists():
        make_model_folder(base)
        with_own_code(base)
        (tmp_path / "data").mkdir()
        (tmp_path / "data" / "train.jsonl").write_text(json.dumps({"messages": [{"role": "user", "content": "x"}]})
                                                       + "\n")
    code = trainer.main(["--base-model", str(base), "--data", str(tmp_path / "data"), "--out",
                         str(tmp_path / f"run{len(list(tmp_path.glob('run*')))}"), *extra, "--train"],
                        hardware=gpu(20000), env=FULL_ENV)
    return code, jobs


def test_the_job_carries_the_approval_and_an_unapproved_flag_is_refused(tmp_path, monkeypatch, capsys):
    code, jobs = _train(tmp_path, monkeypatch)
    assert code == 0 and "trust_remote_code" not in jobs[0]                  # not asked: the job of before
    code, jobs = _train(tmp_path, monkeypatch, "--trust-remote-code")
    assert code == 2 and jobs == [] and "--trust-remote-code needs the owner's active approval" in capsys.readouterr().err
    remote_code.approve(tmp_path / "approvals", REPO, COMMIT)
    code, jobs = _train(tmp_path, monkeypatch, "--trust-remote-code")
    assert code == 0 and jobs[0]["trust_remote_code"] is True
    assert jobs[0]["remote_code_approvals"] == str(tmp_path / "approvals")


def test_a_resume_turns_it_off_when_the_approval_was_revoked(tmp_path, capsys):
    base = make_model_folder(tmp_path / "base", size=1000)
    with_own_code(base)
    approvals = tmp_path / "approvals"
    remote_code.approve(approvals, REPO, COMMIT)
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    job = {"base_model": str(base), "trust_remote_code": True, "remote_code_approvals": str(approvals)}
    assert lora_fit.recheck_remote_code(run_dir, job) is job and not (run_dir / "plan.json").exists()
    remote_code.revoke(approvals, REPO, COMMIT)
    kept = lora_fit.recheck_remote_code(run_dir, job)
    assert kept["trust_remote_code"] is False and json.loads((run_dir / "plan.json").read_text()) == kept
    assert "revoked" in capsys.readouterr().out
    plain = {"base_model": str(base)}
    assert lora_fit.recheck_remote_code(run_dir, plain) is plain


# --------------------------------------------------------------------------- #
# The workers and the export's merge
# --------------------------------------------------------------------------- #

def test_the_workers_pass_the_flag_only_when_the_job_says_true():
    assert worker.remote_code_kwargs({"trust_remote_code": True}) == {"trust_remote_code": True}
    for job in ({}, {"trust_remote_code": False}, {"trust_remote_code": "yes"}, {"trust_remote_code": 1}):
        assert worker.remote_code_kwargs(job) == {}


def test_the_merge_command_carries_it_only_while_the_approval_is_active(tmp_path):
    base = make_model_folder(tmp_path / "base", size=1000)
    with_own_code(base)
    approvals = tmp_path / "approvals"
    remote_code.approve(approvals, REPO, COMMIT)
    adapter = tmp_path / "run" / "adapter"
    adapter.mkdir(parents=True)
    (adapter / "adapter_config.json").write_text(json.dumps({"base_model_name_or_path": str(base)}))
    (adapter / "adapter_model.safetensors").write_bytes(b"\0" * 16)

    def merge_command() -> list[str]:
        plan = export.plan_export(adapter, "merged", "", "", "", "/py", str(base), export.LlamaCpp())
        assert not plan.refusal, plan.refusal
        return next(command for command in plan.commands if str(export.MERGE) in command)

    assert "--trust-remote-code" not in merge_command()                       # no plan.json: never
    (tmp_path / "run" / "plan.json").write_text(json.dumps({"trust_remote_code": True,
                                                            "remote_code_approvals": str(approvals)}))
    assert merge_command()[-1] == "--trust-remote-code"
    remote_code.revoke(approvals, REPO, COMMIT)
    assert "--trust-remote-code" not in merge_command()


def test_the_merge_script_accepts_the_flag(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(merge, "merge", lambda *args: seen.append(args) or {"notes": [], "dtype": "bfloat16",
                                                                           "rounding": "nearest", "parameters": 1,
                                                                           "out": "x"})
    base, adapter = tmp_path / "base", tmp_path / "adapter"
    for folder, marker in ((base, "config.json"), (adapter, "adapter_config.json")):
        folder.mkdir()
        (folder / marker).write_text("{}")
    arguments = ["--base", str(base), "--adapter", str(adapter), "--out", str(tmp_path / "out")]
    assert merge.main(arguments) == 0 and merge.main([*arguments, "--trust-remote-code"]) == 0
    assert [args[-1] for args in seen] == [False, True]
