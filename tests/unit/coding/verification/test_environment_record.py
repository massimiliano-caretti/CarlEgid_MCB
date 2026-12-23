"""
PC-8.11, the environment of a green check (engine/coding/verification/environment_record.py, environment_rerun.py):
the content snapshot names HEAD and the blob of every changed file (deleted ones as None) without writing to the
repository; only the passing commands CarlEgid chose after the last edit are kept, the work folder as {work}; a turn
that is not green records nothing; attach() puts the record in the proof, the run part and the project's store (not
for a temporary chat, not with the setting off); availability() names every change (folder, sandbox, image,
interpreter, lock file, packages, remote) and rerun() refuses with them, else runs the argv with {work} replaced.
"""

from __future__ import annotations

import asyncio
import shlex
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.coding.verification import environment_record as records
from engine.coding.verification import environment_rerun as rerunning
from engine.coding.verification.evidence import EvidenceLog, RunRecord

# no background maintenance: a commit may start "git maintenance run --auto", whose lock in .git/objects raced the
# "nothing written" check (seen in the 0789 suite, 2026-12-23)
GIT = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "maintenance.auto=false", "-c", "gc.auto=0"]


def _repo(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "app.py").write_text("def add(a, b):\n    return a + b\n")
    (root / "old.py").write_text("x = 1\n")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), *GIT, "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(root), *GIT, "commit", "-qm", "start"], check=True)
    return root


def _blob(root: Path, name: str) -> str:
    return subprocess.run(["git", "-C", str(root), "hash-object", name], capture_output=True, text=True,
                          check=True).stdout.strip()


def test_the_snapshot_names_head_and_the_blob_of_every_changed_file(tmp_path):
    root = _repo(tmp_path / "p")
    (root / "app.py").write_text("def add(a, b):\n    return b + a\n")
    (root / "new.py").write_text("y = 2\n")
    (root / "old.py").unlink()
    objects_before = sorted(p.name for p in (root / ".git" / "objects").rglob("*"))
    snapshot = records.content_snapshot(root)
    head = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    assert snapshot["head"] == head
    assert snapshot["files"] == {"app.py": _blob(root, "app.py"), "new.py": _blob(root, "new.py"), "old.py": None}
    assert sorted(p.name for p in (root / ".git" / "objects").rglob("*")) == objects_before    # nothing written
    assert records.content_snapshot(tmp_path) == {}                                             # not a repository


def _session(work: Path) -> SimpleNamespace:
    log = EvidenceLog()
    junit = f"--junitxml={work}/artifacts/3/junit.xml"
    log.record(RunRecord("test", "baseline", "pytest -q", "pytest", passed=["t"], exit_code=0, edit_generation=0))
    log.record(RunRecord("test", "impact", "pytest -q tests/a.py", "pytest", passed=["t"], exit_code=0,
                         edit_generation=1))                                              # before the last edit
    log.record(RunRecord("test", "final", shlex.join(["python", "-m", "pytest", "-q", junit, "tests"]), "pytest",
                         passed=["t", "u"],
                         exit_code=0, edit_generation=2))
    log.record(RunRecord("test", "shell", "make test", "", counts={"passed": 3}, exit_code=0, edit_generation=2))
    log.record(RunRecord("test", "final", "(cached baseline)", "pytest", passed=["t"], exit_code=0, cached=True,
                         edit_generation=2))
    log.record(RunRecord("test", "redgreen", "pytest -q t", "pytest", failed=["t"], exit_code=1, in_copy=True,
                         edit_generation=2))
    log.record(RunRecord("test", "run_tests", "pytest -q tests/b.py", "pytest", failed=["b"], exit_code=1,
                         edit_generation=2))
    return SimpleNamespace(evidence=log, generation=2, work_dir=work)


def test_only_the_passing_commands_carlegid_chose_after_the_last_edit_are_kept(tmp_path):
    rows = records.rerunnable_commands(_session(tmp_path / "work dir"))
    assert [row["source"] for row in rows] == ["final"]
    assert rows[0]["argv"] == ["python", "-m", "pytest", "-q", "--junitxml={work}/artifacts/3/junit.xml", "tests"]
    assert rows[0]["passed"] == 2


GREEN = {"status": "ok", "proof": {"tree": "git:abc", "tests": {"ran": True, "after_last_change": True, "failed": 0}}}


def _context(tmp_path, root: Path, learn: bool = True, record_setting: bool = True):
    agent = SimpleNamespace(verification_environment_record=record_setting, sandbox="task")
    settings = SimpleNamespace(agent=agent, paths=SimpleNamespace(data_dir=tmp_path / "data"))
    return SimpleNamespace(services=SimpleNamespace(settings=settings), conversation_id="chat1", project_root=root,
                           learn=learn, remote=None)


@pytest.fixture()
def quiet_probes(monkeypatch):
    """No sandbox / interpreter probing: what this computer offers is given."""
    monkeypatch.setattr(records, "sandbox_facts", lambda settings, context=None: {
        "kind": "container", "available": True,
        "container": {"runtime": "podman", "image": "img:1", "image_id": "sha256:aaa"}})
    monkeypatch.setattr(records, "local_sandbox", lambda settings: {
        "kind": "container", "container": {"runtime": "podman", "image": "img:1", "image_id": "sha256:aaa"}})
    monkeypatch.setattr(records, "runtime_facts", lambda root: {
        "system": "Linux x86_64", "runtimes": {"Python": "3.12.3"}, "managers": ["uv (uv.lock)"],
        "dependencies": {"Python": ["fastapi 0.110.0"]}, "python": {"path": "/usr/bin/true", "version": "3.12.3"}})


def test_a_turn_that_is_not_green_records_nothing(tmp_path, quiet_probes):
    root = _repo(tmp_path / "p")
    context = _context(tmp_path, root)
    for card in ({"status": "issues", "proof": GREEN["proof"]},
                 {"status": "ok", "proof": {"tests": {"ran": True, "after_last_change": False}}},
                 {"status": "ok", "proof": {"tests": {"ran": True, "after_last_change": True, "failed": 1}}},
                 {"status": "ok"}):
        assert records.build(card, _session(tmp_path), context, root) is None


def test_attach_keeps_the_record_with_the_proof_the_run_and_the_project(tmp_path, quiet_probes):
    root = _repo(tmp_path / "p")
    (root / "uv.lock").write_text("lock v1\n")
    context = _context(tmp_path, root)
    parts = {}
    loop = SimpleNamespace(task_recorder=SimpleNamespace(set_part=lambda name, value: parts.__setitem__(name, value)))
    card = {"status": "ok", "proof": dict(GREEN["proof"])}
    asyncio.run(records.attach(card, _session(tmp_path / "w"), context, loop))
    record = card["proof"]["environment"]
    assert record["sandbox"]["container"]["image"] == "img:1" and record["lock_files"].keys() == {"uv.lock"}
    assert record["commands"][0]["source"] == "final" and record["content"]["head"]
    assert parts["proof"]["environment"]["id"] == record["id"]
    data = tmp_path / "data"
    assert records.find(data, record["id"])["id"] == record["id"]
    assert records.latest_for(data, root / "sub")["id"] == record["id"]            # a folder inside the project
    assert "Python 3.12.3" in records.summary(record) and "podman img:1" in records.summary(record)
    temporary = {"status": "ok", "proof": dict(GREEN["proof"])}
    asyncio.run(records.attach(temporary, _session(tmp_path / "w"), _context(tmp_path, root, learn=False), None))
    assert temporary["proof"]["environment"] and len(records.records_for(data, root)) == 1   # proof only
    off = {"status": "ok", "proof": dict(GREEN["proof"])}
    asyncio.run(records.attach(off, _session(tmp_path / "w"), _context(tmp_path, root, record_setting=False), None))
    assert "environment" not in off["proof"]


def _record(tmp_path, quiet_probes_unused=None) -> tuple[dict, Path]:
    root = _repo(tmp_path / "p")
    (root / "uv.lock").write_text("lock v1\n")
    context = _context(tmp_path, root)
    record = records.build(dict(GREEN), _session(tmp_path / "w"), context, root)
    return record, root


def test_availability_names_every_change(tmp_path, quiet_probes, monkeypatch):
    record, root = _record(tmp_path)
    settings = _context(tmp_path, root).services.settings
    assert rerunning.availability(record, settings) == []
    (root / "uv.lock").write_text("lock v2\n")
    assert any("uv.lock" in reason for reason in rerunning.availability(record, settings))
    (root / "uv.lock").write_text("lock v1\n")
    monkeypatch.setattr(records, "local_sandbox", lambda settings: {
        "kind": "container", "container": {"runtime": "podman", "image": "img:1", "image_id": "sha256:bbb"}})
    assert any("img:1" in reason for reason in rerunning.availability(record, settings))       # re-pulled tag
    monkeypatch.setattr(records, "local_sandbox", lambda settings: {"kind": "bubblewrap"})
    assert any("bubblewrap" in reason for reason in rerunning.availability(record, settings))
    moved = {**record, "python": {"path": str(tmp_path / "gone" / "python"), "version": "3.12.3"}}
    assert any("gone" in reason for reason in rerunning.availability(moved, settings))
    assert "remote" in rerunning.availability({**record, "sandbox": {"kind": "ssh-remote", "url": "ssh://h/p"}},
                                              settings)[0]
    assert str(tmp_path / "nowhere") in rerunning.availability({**record, "project": str(tmp_path / "nowhere")},
                                                               settings)[0]


def test_rerun_refuses_a_changed_environment_and_runs_the_same_argv_otherwise(tmp_path, quiet_probes, monkeypatch):
    from engine.coding.verification import loop_hooks

    record, root = _record(tmp_path)
    context = _context(tmp_path, root)
    ran = []

    def executor(context, writable):
        async def execute(argv, cwd, timeout_s, env):
            ran.append((argv, cwd, writable))
            return 0, "2 passed in 0.10s"
        return execute

    monkeypatch.setattr(loop_hooks, "sandboxed_executor", executor)
    result = asyncio.run(rerunning.rerun(record, context))
    work = tmp_path / "data" / "verification" / "reruns" / record["id"]
    assert result["ok"] and result["results"][0]["passed"] == 2
    argv, cwd, writable = ran[0]
    assert f"--junitxml={work}/artifacts/3/junit.xml" in argv and cwd == root.resolve() and work in writable
    monkeypatch.setattr(records, "local_sandbox", lambda settings: {"kind": "none"})
    with pytest.raises(rerunning.EnvironmentChanged) as refused:
        asyncio.run(rerunning.rerun(record, context))
    assert "none" in refused.value.reasons[0] and len(ran) == 1
