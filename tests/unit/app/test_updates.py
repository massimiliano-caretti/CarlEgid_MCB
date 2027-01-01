"""
Settings > Updates (docs/UPDATES.md): the check (engine/app/updates.py) against a local "GitHub" (a bare repository
named CarlEgid_MCB.git) says up to date, available with the CHANGELOG notes, the commits and the Action lines,
ahead (the development copy) and diverged; it refuses a remote that is not CarlEgid's, a changed tracked file, an
untracked file the update would overwrite and an engine requirement this environment does not satisfy. The update
(engine/app/update_apply.py) waits while a chat runs, fast-forwards to exactly the checked commit, and goes back to
the previous commit when the new version does not answer. The push check (scripts/ci/check_release_notes.py) wants
the version raised, the notes of that version, requirement changes said and no rewritten history. No CarlEgid is
started or stopped and nothing leaves this computer: the stop, the start and the engine's answer are fakes.
"""

from __future__ import annotations

import io
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

import pytest

from engine.app import update_apply, updates
from engine.core.platform import os_support

ROOT = Path(__file__).resolve().parents[3]
GIT = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "init.defaultBranch=main",
       "-c", "commit.gpgsign=false"]


def run(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *GIT, *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def commit(repo: Path, files: dict[str, str], message: str) -> str:
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)
    run(repo, "add", "-A")
    run(repo, "commit", "-qm", message)
    return run(repo, "rev-parse", "HEAD")


CHANGELOG = "# CarlEgid changes\n\n## G:001.0002 - 2026-11-29\n- A new button\n- Action: install foo\n\n" \
            "## G:001.0001 - 2026-11-28\n- The start\n"


@pytest.fixture
def github(tmp_path) -> dict:
    """{remote: the bare repository, dev: the copy that pushes, copy: the installed copy}."""
    remote = tmp_path / "CarlEgid_MCB.git"
    run(tmp_path, "init", "-q", "--bare", str(remote))
    dev = tmp_path / "dev"
    run(tmp_path, "clone", "-q", remote.as_uri(), str(dev))
    commit(dev, {"config/VERSION": "G:001.0001\n", "app.py": "print(1)\n", ".gitignore": "data/\n",
                 "requirements/engine.txt": "packaging>=1\n",
                 "CHANGELOG.md": "# CarlEgid changes\n\n## G:001.0001 - 2026-11-28\n- The start\n"}, "start")
    run(dev, "push", "-q", "origin", "HEAD:main")
    copy = tmp_path / "copy"
    run(tmp_path, "clone", "-q", remote.as_uri(), str(copy))
    return {"remote": remote, "dev": dev, "copy": copy}


def release(dev: Path, extra: dict | None = None) -> str:
    sha = commit(dev, {"config/VERSION": "G:001.0002\n", "app.py": "print(2)\n", "CHANGELOG.md": CHANGELOG,
                       **(extra or {})}, "Version two")
    run(dev, "push", "-q", "origin", "HEAD:main")
    return sha


def test_up_to_date_then_available_with_its_notes(github):
    copy = github["copy"]
    assert updates.inspect(copy)["state"] == updates.UP_TO_DATE
    sha = release(github["dev"])
    found = updates.inspect(copy)
    assert found["state"] == updates.AVAILABLE and found["can_update"] and found["remote_head"] == sha
    assert not found["rewritten"] and "rewrite" not in found                 # a plain fast-forward
    assert (found["version"], found["remote_version"], found["behind"]) == ("G:001.0001", "G:001.0002", 1)
    assert found["commits"][0]["subject"] == "Version two"
    assert found["notes"] == [{"version": "G:001.0002", "title": "2026-11-29", "lines": ["A new button"],
                               "actions": ["install foo"]}]
    assert (copy / "app.py").read_text() == "print(1)\n"                  # the check never changes a file


def test_what_blocks_an_update(github):
    copy = github["copy"]
    release(github["dev"], {"new.txt": "from GitHub\n"})
    (copy / "app.py").write_text("print('mine')\n")
    (copy / "new.txt").write_text("mine, untracked\n")
    found = updates.inspect(copy)
    texts = " ".join(item["text"] for item in found["blockers"])
    assert not found["can_update"] and "app.py" in texts and "new.txt" in texts
    assert found["blockers"][0]["key"].startswith("Files of CarlEgid changed")   # the page translates the template
    (copy / "data").mkdir()
    (copy / "data" / "chat.db").write_text("ignored by git: never a blocker")
    run(copy, "checkout", "-q", "--", "app.py")
    (copy / "new.txt").unlink()
    assert updates.inspect(copy)["can_update"]


def test_missing_engine_requirements_block_and_are_named(github):
    release(github["dev"], {"requirements/engine.txt": "packaging>=1\nsurely-not-installed-carlegid-pkg>=1.0\n"})
    found = updates.inspect(github["copy"])
    assert found["requirements"]["changed"] == ["requirements/engine.txt"]
    assert found["requirements"]["missing"] == ["surely-not-installed-carlegid-pkg>=1.0"]
    assert not found["can_update"]
    assert updates.unmet(["packaging>=1", "packaging<1"]) == [f"packaging<1 (installed: {__import__('packaging').__version__})"]


def test_ahead_diverged_and_a_foreign_remote(github, tmp_path):
    copy = github["copy"]
    commit(copy, {"local.py": "x = 1\n"}, "local work")
    assert updates.inspect(copy)["state"] == updates.AHEAD                 # the development copy: nothing to update
    release(github["dev"])
    found = updates.inspect(copy)
    assert found["state"] == updates.DIVERGED and not found["can_update"]
    other = tmp_path / "Other.git"
    run(tmp_path, "init", "-q", "--bare", str(other))
    run(copy, "remote", "set-url", "origin", other.as_uri())
    found = updates.inspect(copy)
    assert found["state"] == updates.UNAVAILABLE and "is not CarlEgid's GitHub repository" in found["error"]["text"]
    plain = tmp_path / "unpacked"
    plain.mkdir()
    assert "not installed with git" in updates.inspect(plain)["error"]["text"]


def test_the_last_check_is_kept(github, tmp_path):
    data = tmp_path / "data_dir"
    assert updates.last_check(data) == {}
    answer = updates.check(data, github["copy"])
    assert updates.last_check(data)["state"] == answer["state"] == updates.UP_TO_DATE


# --------------------------------------------------------------------------- the update itself


def _config(tmp_path) -> dict:
    return {"paths": {"data_dir": str(tmp_path / "data_dir")}}


def test_it_waits_then_fast_forwards_to_the_checked_commit(github, tmp_path):
    copy, sha = github["copy"], release(github["dev"])
    updates.inspect(copy)                                                  # the fetch of the check
    later = commit(github["dev"], {"app.py": "print(3)\n"}, "after the check")
    run(github["dev"], "push", "-q", "origin", "HEAD:main")
    updates.inspect(copy)                                                  # GitHub moved on: not taken
    answers, calls = [["a chat turn is running (c1)"], []], []
    code = update_apply.run(_config(tmp_path), sha, "G:001.0002", root=copy, sleep=lambda s: None,
                            reasons=lambda cfg: answers.pop(0), stop=lambda cfg, force=False: calls.append("stop"),
                            start=lambda root: calls.append("start"), running=lambda cfg: True,
                            answered=lambda cfg: "G:001.0002")
    state = update_apply.status(tmp_path / "data_dir")
    assert code == 0 and state["state"] == update_apply.DONE and calls == ["stop", "start"]
    assert run(copy, "rev-parse", "HEAD") == sha != later and (copy / "app.py").read_text() == "print(2)\n"


def test_a_version_that_does_not_start_is_undone(github, tmp_path):
    copy = github["copy"]
    before = run(copy, "rev-parse", "HEAD")
    sha = release(github["dev"])
    updates.inspect(copy)
    calls = []
    code = update_apply.run(_config(tmp_path), sha, "G:001.0002", root=copy, sleep=lambda s: None,
                            reasons=lambda cfg: [], stop=lambda cfg, force=False: calls.append(("stop", force)),
                            start=lambda root: calls.append("start"), running=lambda cfg: True,
                            answered=lambda cfg: "")
    state = update_apply.status(tmp_path / "data_dir")
    assert code == 1 and state["state"] == update_apply.ROLLED_BACK and state["previous"] == before
    assert run(copy, "rev-parse", "HEAD") == before and (copy / "app.py").read_text() == "print(1)\n"
    assert calls == [("stop", False), "start", ("stop", True), "start"]
    assert "did not start" in state["error"]["text"]


def test_a_stopped_carlegid_or_a_changed_file_is_never_updated(github, tmp_path):
    copy = github["copy"]
    sha = release(github["dev"])
    updates.inspect(copy)

    def never(*args, **kwargs):
        raise AssertionError("must not stop or start")

    common = dict(root=copy, sleep=lambda s: None, reasons=lambda cfg: [], stop=never, start=never,
                  answered=never)
    assert update_apply.run(_config(tmp_path), sha, running=lambda cfg: False, **common) == 1
    assert update_apply.status(tmp_path / "data_dir")["state"] == update_apply.NOT_RUNNING
    (copy / "app.py").write_text("edited meanwhile\n")
    assert update_apply.run(_config(tmp_path), sha, running=lambda cfg: True, **common) == 1
    assert update_apply.status(tmp_path / "data_dir")["state"] == update_apply.FAILED
    assert (copy / "app.py").read_text() == "edited meanwhile\n"


@pytest.mark.skipif(sys.platform != "win32", reason="taskkill follows the Windows process tree")
def test_windows_update_worker_survives_the_engine_shutdown():
    # The engine remains alive while the relay exits and leaves the worker behind.
    engine_code = (
        "import subprocess, sys; "
        "worker = subprocess.run([sys.executable, '-c', sys.argv[1]], stdout=subprocess.PIPE, "
        "stderr=subprocess.DEVNULL, text=True, check=True, timeout=10); "
        "print(worker.stdout, end='', flush=True); sys.stdin.read()"
    )
    relay_code = (
        "import sys; from engine.app.update_apply import _launch_worker; "
        "print(_launch_worker([sys.executable, '-c', 'import time; time.sleep(30)']))"
    )
    with subprocess.Popen([sys.executable, "-c", engine_code, relay_code], cwd=ROOT, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True) as engine:
        worker = None
        try:
            worker = int(engine.stdout.readline())
            os_support.kill_tree(engine.pid)
            engine.wait(timeout=10)
            assert os_support.pid_alive(worker)
        finally:
            if engine.poll() is None:
                engine.kill()
            if worker is not None and os_support.pid_alive(worker):
                os_support.kill_tree(worker)


def test_spawn_failure_is_reported_and_can_be_retried(tmp_path):
    def broken(*_):
        raise OSError("cannot start the update worker")

    result = update_apply.schedule(tmp_path, "first", spawn=broken)
    assert result["state"] == update_apply.FAILED
    assert update_apply.status(tmp_path)["error"]
    assert update_apply.schedule(tmp_path, "second", spawn=lambda *_: 123)["target"] == "second"


def test_the_restart_waits_for_the_interface_after_the_engine_answers(monkeypatch):
    from engine.app import launch

    config = {}
    interface = launch.interface_url(config)
    version = launch.health_url(config).replace("/api/health", "/api/version")
    requests = []

    class Opener:
        def open(self, url, timeout):
            requests.append(url)
            if url == version:
                return io.BytesIO(b'{"version":"G:001.0002"}')
            if requests.count(interface) == 1:
                raise OSError("the interface is still starting")
            return io.BytesIO(b"ready")

    monkeypatch.setattr(urllib.request, "build_opener", lambda *_: Opener())
    monkeypatch.setattr(update_apply.time, "sleep", lambda _: None)
    assert update_apply._engine_version(config) == "G:001.0002"
    assert requests == [version, interface, version, interface]


@pytest.mark.parametrize("state, version, expected", [
    ("starting", None, "done"), ("updating", None, "done"),              # the code is in place: the update is there
    ("starting", "G:999.9999", "failed"), ("stopping", None, "failed"), ("starting", "", "failed")])
def test_a_helper_cut_after_the_new_code_was_in_place_is_not_a_failure(tmp_path, state, version, expected):
    from engine.core import version as carlegid_version

    update_apply._write(tmp_path, pid=None, requested_at=1.0, state=state, target="t",
                        version=carlegid_version.current() if version is None else version)
    assert update_apply.status(tmp_path)["state"] == expected


def test_one_update_at_a_time_and_cancel(tmp_path):
    spawned = []
    first = update_apply.schedule(tmp_path, "abc", "G:001.0002", spawn=lambda *a: spawned.append(a) or os_pid())
    again = update_apply.schedule(tmp_path, "def", spawn=lambda *a: spawned.append(a) or 1)
    assert first["state"] == again["state"] == update_apply.WAITING and len(spawned) == 1
    assert again["target"] == "abc"


def os_pid() -> int:
    import os

    return os.getpid()


# --------------------------------------------------------------------------- the push check


def _check(repo: Path, base: str, head: str) -> list[str]:
    sys.path.insert(0, str(ROOT / "scripts" / "ci"))
    import check_release_notes as checker

    original = checker.ROOT
    checker.ROOT = repo
    try:
        return checker.problems(base, head)
    finally:
        checker.ROOT = original


def test_the_push_check(github):
    dev = github["dev"]
    base = run(dev, "rev-parse", "HEAD")
    silent = commit(dev, {"app.py": "print(5)\n"}, "no version, no notes")
    found = _check(dev, base, silent)
    assert any("raise it" in p for p in found)
    run(dev, "reset", "-q", "--hard", base)
    unnoted = commit(dev, {"config/VERSION": "G:001.0002\n"}, "a version without its notes")
    assert any("no section" in p for p in _check(dev, base, unnoted))
    run(dev, "reset", "-q", "--hard", base)
    good = commit(dev, {"config/VERSION": "G:001.0002\n", "CHANGELOG.md": CHANGELOG,
                        "requirements/engine.txt": "packaging>=2\n"}, "good")
    assert _check(dev, base, good) == []                                   # the Action line says the requirement
    quiet = commit(dev, {"config/VERSION": "G:001.0003\n", "requirements/engine.txt": "packaging>=3\n",
                         "CHANGELOG.md": "## G:001.0003 - x\n- faster\n" + CHANGELOG}, "quiet requirements")
    assert any("requirements changed" in p for p in _check(dev, good, quiet))
    run(dev, "reset", "-q", "--hard", base)
    rewritten = commit(dev, {"config/VERSION": "G:001.0002\n", "CHANGELOG.md": CHANGELOG}, "rewritten")
    assert any("history rewritten" in p for p in _check(dev, good, rewritten))


def test_the_push_check_wants_the_owner_alone(github):
    """Rule 6: every pushed commit by the owner (author and committer), no co-author line."""
    dev = github["dev"]
    base = run(dev, "rev-parse", "HEAD")
    files = {"config/VERSION": "G:001.0002\n", "CHANGELOG.md": CHANGELOG}
    good = commit(dev, files, "the owner's")
    assert _check(dev, base, good) == []
    assert _check(dev, "", good) == []                                     # a first push: the root's author
    run(dev, "reset", "-q", "--hard", base)
    (dev / "app.py").write_text("print(7)\n")
    run(dev, "add", "-A")
    subprocess.run(["git", "-c", "user.name=Someone Else", "-c", "user.email=else@example.invalid",
                    "-c", "commit.gpgsign=false", "commit", "-qm", "theirs"], cwd=dev, check=True)
    other = commit(dev, files, "then the owner's")
    found = _check(dev, base, other)
    assert len(found) == 1 and "Someone Else" in found[0] and "not the owner's alone" in found[0]
    run(dev, "reset", "-q", "--hard", base)
    for trailer in ("Co-Authored-By: A Helper <helper@example.invalid>", "Signed-off-by: x <x@example.invalid>"):
        run(dev, "reset", "-q", "--hard", base)
        tagged = commit(dev, files, f"with a trailer\n\n{trailer}")
        assert any("Co-Authored-By" in p for p in _check(dev, base, tagged))
    run(dev, "reset", "-q", "--hard", base)
    sys.path.insert(0, str(ROOT / "scripts" / "ci"))
    import check_release_notes as checker

    side = commit(dev, {"app.py": "print(8)\n"}, "a side branch\n\nCo-Authored-By: A Helper <h@example.invalid>")
    pushed = f"refs/heads/side {side} refs/heads/side {'0' * 40}"
    original, checker.ROOT = checker.ROOT, dev
    try:
        assert any("Co-Authored-By" in p for p in checker.pre_push("origin", [pushed]))   # every branch, not main only
        assert checker.pre_push("elsewhere", [pushed]) == []
    finally:
        checker.ROOT = original



# --------------------------------------------------------------------------- #
# Back to the version before the last update
# --------------------------------------------------------------------------- #

def _updated(github, tmp_path) -> tuple[Path, str, str]:
    """The copy after a good update to version two: (copy, the commit before, the update's commit)."""
    copy = github["copy"]
    before, sha = run(copy, "rev-parse", "HEAD"), release(github["dev"])
    updates.inspect(copy)
    assert _go(tmp_path, copy, sha, "G:001.0002", "G:001.0002") == 0
    return copy, before, sha


def _go(tmp_path, copy: Path, target: str, version: str, answer: str, **more) -> int:
    return update_apply.run(_config(tmp_path), target, version, root=copy, sleep=lambda s: None,
                            reasons=lambda cfg: [], stop=lambda cfg, force=False: None, start=lambda root: None,
                            running=lambda cfg: True, answered=lambda cfg: answer, **more)


def test_back_to_the_version_before_and_only_once(github, tmp_path):
    copy, before, _ = _updated(github, tmp_path)
    data = tmp_path / "data_dir"
    back = update_apply.way_back(data, copy)
    assert back == {"target": before, "version": "G:001.0001", "migrated": False}
    assert _go(tmp_path, copy, back["target"], back["version"], "G:001.0001", back=True) == 0
    state = update_apply.status(data)
    assert state["state"] == update_apply.DONE and state["back"] and state["running_version"] == "G:001.0001"
    assert run(copy, "rev-parse", "HEAD") == before and (copy / "app.py").read_text() == "print(1)\n"
    assert update_apply.way_back(data, copy) is None                       # not a second step back
    assert updates.inspect(copy)["can_update"]                             # and the update can be taken again


def test_an_update_that_migrated_the_data_is_not_taken_back_by_the_button(github, tmp_path):
    copy, _, _ = _updated(github, tmp_path)
    data = tmp_path / "data_dir"
    copies = data / "backups" / "pre_migration"
    copies.mkdir(parents=True)
    old, new = copies / "chat_history-v40-to-v41-20260101T000000Z.sqlite", copies / "chat_history-v41-to-v42-x.sqlite"
    old.write_bytes(b"")
    os.utime(old, (1, 1))
    assert update_apply.way_back(data, copy)["migrated"] is False          # an older update's copy
    new.write_bytes(b"")
    assert update_apply.way_back(data, copy)["migrated"] is True


def test_a_version_before_that_does_not_start_leaves_the_copy_where_it_was(github, tmp_path):
    copy, before, sha = _updated(github, tmp_path)
    assert _go(tmp_path, copy, before, "G:001.0001", "", back=True) == 1
    state = update_apply.status(tmp_path / "data_dir")
    assert state["state"] == update_apply.FAILED and "earlier version did not start" in state["error"]["text"]
    assert run(copy, "rev-parse", "HEAD") == sha and (copy / "app.py").read_text() == "print(2)\n"


def test_no_way_back_when_the_copy_moved_or_has_local_changes(github, tmp_path):
    copy, before, sha = _updated(github, tmp_path)
    data = tmp_path / "data_dir"
    (copy / "app.py").write_text("mine\n")
    assert _go(tmp_path, copy, before, "G:001.0001", "G:001.0001", back=True) == 1       # a changed file is never lost
    assert (copy / "app.py").read_text() == "mine\n" and run(copy, "rev-parse", "HEAD") == sha
    run(copy, "checkout", "-q", "--", "app.py")
    update_apply._write(data, state=update_apply.DONE, target=sha, previous=before)
    assert update_apply.way_back(data, copy)
    commit(copy, {"other.py": "1\n"}, "my own commit")
    assert update_apply.way_back(data, copy) is None
    update_apply._write(data, state=update_apply.ROLLED_BACK, target=sha, previous=before)
    assert update_apply.way_back(data, copy) is None
