"""
GitHub's history rewritten once (docs/UPDATES.md, "A rewritten history"; engine/app/updates_rewrite.py): a local
"GitHub" (a bare CarlEgid_MCB.git) is rewritten with git filter-branch (a file removed from every commit, a word
replaced in the commit messages, subjects included; authors and dates kept) and force-pushed. An installed copy with
no commit of its own sees an available update marked rewritten and follows it (safety ref, `git reset --keep`, the
start check, the way back); a copy with a commit of its own, a changed tracked file or a commit the rewrite dropped
stays where it is. Only temporary repositories; the stop, the start and the engine's answer are fakes.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from engine.app import update_apply, updates, updates_rewrite

GIT = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "init.defaultBranch=main",
       "-c", "commit.gpgsign=false"]
SECRET_NOTE = "secret.md"


def run(cwd: Path, *args: str, env: dict | None = None) -> str:
    return subprocess.run(["git", *GIT, *args], cwd=cwd, check=True, capture_output=True, text=True,
                          env={**os.environ, **(env or {})}).stdout.strip()


def commit(repo: Path, files: dict[str, str], message: str, when: int) -> str:
    """A commit dated `when` (seconds since 1 Dec 2026): as a real history, every commit at its own time."""
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)
    run(repo, "add", "-A")
    date = f"{1_796_083_200 + when} +0000"
    run(repo, "commit", "-qm", message, env={"GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date})
    return run(repo, "rev-parse", "HEAD")


def push(dev: Path, force: bool = False) -> str:
    run(dev, "push", "-q", *(["-f"] if force else []), "origin", "HEAD:main")
    return run(dev, "rev-parse", "HEAD")


def rewrite_github(dev: Path, prune_empty: bool = False, email: str = "") -> None:
    """The one-off rewrite: secret.md out of every commit, "secret" -> "hidden" in every message (and every e-mail
    replaced when given); force-pushed."""
    emails = ["--env-filter", f"export GIT_AUTHOR_EMAIL={email} GIT_COMMITTER_EMAIL={email}"] if email else []
    run(dev, "filter-branch", "-f", *(["--prune-empty"] if prune_empty else []), *emails,
        "--index-filter", f"git rm -q --cached --ignore-unmatch {SECRET_NOTE}",
        "--msg-filter", "sed s/secret/hidden/g", "--", "main", env={"FILTER_BRANCH_SQUELCH_WARNING": "1"})
    push(dev, force=True)


@pytest.fixture
def github(tmp_path) -> dict:
    """{remote, dev (the copy that pushes), copy (installed at version two, before the rewrite)}."""
    remote = tmp_path / "CarlEgid_MCB.git"
    run(tmp_path, "init", "-q", "--bare", str(remote))
    dev = tmp_path / "dev"
    run(tmp_path, "clone", "-q", remote.as_uri(), str(dev))
    commit(dev, {"config/VERSION": "G:001.0001\n", "app.py": "print(1)\n", ".gitignore": "data/\n",
                 "requirements/engine.txt": "packaging>=1\n", "CHANGELOG.md": "## G:001.0001 - 2026-12-01\n- Start\n"},
           "start", 0)
    first = push(dev)
    commit(dev, {SECRET_NOTE: "a secret\n", "notes.md": "the secret is elsewhere\n"}, "Add the secret notes", 60)
    commit(dev, {"config/VERSION": "G:001.0002\n", "app.py": "print(2)\n",
                 "CHANGELOG.md": "## G:001.0002 - 2026-12-02\n- Two\n\n## G:001.0001 - 2026-12-01\n- Start\n"},
           "Version two", 120)
    second = push(dev)
    copy = tmp_path / "copy"
    run(tmp_path, "clone", "-q", remote.as_uri(), str(copy))
    (copy / "data").mkdir()
    (copy / "data" / "chat.db").write_text("ignored by git: never touched")
    return {"remote": remote, "dev": dev, "copy": copy, "first": first, "second": second, "tmp": tmp_path}


def release_three(dev: Path) -> str:
    commit(dev, {"config/VERSION": "G:001.0003\n", "app.py": "print(3)\n",
                 "CHANGELOG.md": "## G:001.0003 - 2026-12-03\n- Three\n\n## G:001.0002 - 2026-12-02\n- Two\n"},
           "Version three", 180)
    return push(dev)


def _config(tmp_path) -> dict:
    return {"paths": {"data_dir": str(tmp_path / "data_dir")}}


def _apply(copy: Path, tmp_path: Path, target: str, answer: str = "G:001.0003", calls: list | None = None) -> int:
    calls = [] if calls is None else calls
    return update_apply.run(_config(tmp_path), target, "G:001.0003", root=copy, sleep=lambda s: None,
                            reasons=lambda cfg: [], stop=lambda cfg, force=False: calls.append(("stop", force)),
                            start=lambda root: calls.append("start"), running=lambda cfg: True,
                            answered=lambda cfg: answer)


def test_a_rewritten_history_is_recognised_and_followed(github):
    copy, tmp = github["copy"], github["tmp"]
    old_head = run(copy, "rev-parse", "HEAD")
    rewrite_github(github["dev"])
    target = release_three(github["dev"])
    found = updates.inspect(copy)
    assert found["state"] == updates.AVAILABLE and found["rewritten"] and found["can_update"], found["blockers"]
    assert (found["ahead"], found["behind"], found["remote_head"]) == (0, 1, target)
    assert [row["subject"] for row in found["commits"]] == ["Version three"]       # after the head's counterpart
    assert [note["version"] for note in found["notes"]] == ["G:001.0003"]
    rewrite = found["rewrite"]
    assert rewrite["replaced"] == 2 and rewrite["removed"] == [SECRET_NOTE] and rewrite["removed_count"] == 1
    assert run(copy, "log", "-1", "--format=%s", rewrite["counterpart"]) == "Version two"
    assert updates_rewrite.safety_ref(old_head) in found["rewrite_note"]["text"]
    assert found["rewrite_note"]["key"].startswith("GitHub's history was rewritten")
    assert run(copy, "rev-parse", "HEAD") == old_head and (copy / SECRET_NOTE).exists()   # the check changes nothing

    calls: list = []
    assert _apply(copy, tmp, target, calls=calls) == 0
    state = update_apply.status(tmp / "data_dir")
    ref = updates_rewrite.safety_ref(old_head)
    assert state["state"] == update_apply.DONE and state["rewritten"] and state["safety_ref"] == ref
    assert calls == [("stop", False), "start"]
    assert run(copy, "rev-parse", "HEAD") == target and run(copy, "rev-parse", ref) == old_head
    assert run(copy, "status", "--porcelain") == "" and (copy / "app.py").read_text() == "print(3)\n"
    assert not (copy / SECRET_NOTE).exists() and (copy / "data" / "chat.db").exists()
    assert run(copy, "log", "-1", "--format=%s", f"{target}~2") == "Add the hidden notes"
    assert updates.inspect(copy)["state"] == updates.UP_TO_DATE                   # following GitHub from now on


def test_a_version_that_does_not_start_goes_back_to_the_old_history(github):
    copy, tmp = github["copy"], github["tmp"]
    old_head = run(copy, "rev-parse", "HEAD")
    rewrite_github(github["dev"])
    target = release_three(github["dev"])
    assert updates.inspect(copy)["rewritten"]
    calls: list = []
    assert _apply(copy, tmp, target, answer="", calls=calls) == 1
    state = update_apply.status(tmp / "data_dir")
    assert state["state"] == update_apply.ROLLED_BACK and state["previous"] == old_head
    assert calls == [("stop", False), "start", ("stop", True), "start"]
    assert run(copy, "rev-parse", "HEAD") == old_head and (copy / SECRET_NOTE).exists()
    assert run(copy, "rev-parse", updates_rewrite.safety_ref(old_head)) == old_head
    again = updates.inspect(copy)                                                  # and it can be tried again
    assert again["rewritten"] and again["can_update"]
    assert _apply(copy, tmp, target) == 0 and run(copy, "rev-parse", "HEAD") == target   # the safety ref is reused


def test_a_copy_behind_in_the_old_history_follows_too(github):
    copy = github["copy"]
    run(copy, "reset", "-q", "--hard", f"{github['second']}~1")                   # installed at "Add the secret notes"
    rewrite_github(github["dev"])
    target = release_three(github["dev"])
    found = updates.inspect(copy)
    assert found["rewritten"] and found["can_update"] and found["rewrite"]["replaced"] == 1
    assert [row["subject"] for row in found["commits"]] == ["Version three", "Version two"]
    assert found["behind"] == 2 and found["rewrite"]["removed"] == [SECRET_NOTE]
    assert _apply(copy, github["tmp"], target) == 0 and run(copy, "rev-parse", "HEAD") == target
    # a copy older than every rewritten commit ("start" kept its id): a plain fast-forward, as always
    run(copy, "reset", "-q", "--hard", github["first"])
    found = updates.inspect(copy)
    assert found["state"] == updates.AVAILABLE and not found["rewritten"] and found["behind"] == 3


def test_a_copy_already_on_the_rewritten_history_is_up_to_date(github):
    rewrite_github(github["dev"])
    release_three(github["dev"])
    fresh = github["tmp"] / "fresh"
    run(github["tmp"], "clone", "-q", github["remote"].as_uri(), str(fresh))
    found = updates.inspect(fresh)
    assert found["state"] == updates.UP_TO_DATE and not found["rewritten"]


def test_a_rewrite_without_new_commits_is_followed(github):
    copy, tmp = github["copy"], github["tmp"]
    rewrite_github(github["dev"])
    target = run(github["dev"], "rev-parse", "HEAD")
    found = updates.inspect(copy)
    assert found["rewritten"] and found["behind"] == 0 and found["commits"] == [] and found["can_update"]
    assert update_apply.run(_config(tmp), target, "G:001.0002", root=copy, sleep=lambda s: None,
                            reasons=lambda cfg: [], stop=lambda cfg, force=False: None, start=lambda root: None,
                            running=lambda cfg: True, answered=lambda cfg: "G:001.0002") == 0
    assert run(copy, "rev-parse", "HEAD") == target


def test_a_commit_of_its_own_keeps_the_copy_diverged(github):
    copy, tmp = github["copy"], github["tmp"]
    commit(copy, {"mine.py": "x = 1\n"}, "my own work", 150)
    own = run(copy, "rev-parse", "HEAD")
    rewrite_github(github["dev"])
    target = release_three(github["dev"])
    found = updates.inspect(copy)
    assert found["state"] == updates.DIVERGED and not found["rewritten"] and not found["can_update"]
    assert "never merges" in found["blockers"][0]["text"]
    assert _apply(copy, tmp, target) == 1
    assert update_apply.status(tmp / "data_dir")["state"] == update_apply.FAILED
    assert run(copy, "rev-parse", "HEAD") == own
    assert run(copy, "for-each-ref", updates_rewrite.SAFETY_REFS) == ""


def test_a_changed_tracked_file_is_never_overwritten(github):
    copy, tmp = github["copy"], github["tmp"]
    old_head = run(copy, "rev-parse", "HEAD")
    rewrite_github(github["dev"])
    target = release_three(github["dev"])
    (copy / "app.py").write_text("print('mine')\n")
    found = updates.inspect(copy)
    assert found["rewritten"] and not found["can_update"]
    assert any(item["key"].startswith("Files of CarlEgid changed") for item in found["blockers"])
    assert _apply(copy, tmp, target) == 1
    assert update_apply.status(tmp / "data_dir")["state"] == update_apply.FAILED
    assert run(copy, "rev-parse", "HEAD") == old_head and (copy / "app.py").read_text() == "print('mine')\n"
    code, text = updates_rewrite.follow(copy, old_head, target)                 # even called directly: refused
    assert code != 0 and run(copy, "rev-parse", "HEAD") == old_head
    assert (copy / "app.py").read_text() == "print('mine')\n"


def test_a_commit_the_rewrite_dropped_is_not_a_rewrite(github):
    copy, dev = github["copy"], github["dev"]
    commit(dev, {SECRET_NOTE: "more of it\n"}, "Only the secret", 150)
    push(dev)
    run(copy, "pull", "-q", "--ff-only")
    rewrite_github(dev, prune_empty=True)                         # "Only the secret" became empty: dropped
    found = updates.inspect(copy)
    assert found["state"] == updates.DIVERGED and not found["rewritten"] and not found["can_update"]


def test_the_same_second_and_a_safety_ref_that_points_elsewhere(github, tmp_path):
    repo = tmp_path / "same"
    run(tmp_path, "init", "-q", str(repo))
    base = commit(repo, {"a": "1\n"}, "base", 0)
    one = commit(repo, {"b": "1\n"}, "one", 10)
    two = commit(repo, {"b": "2\n"}, "two", 10)                                  # the same second, the same file
    run(repo, "checkout", "-q", "-b", "rewritten", base)
    commit(repo, {"b": "one\n"}, "one", 10)
    other = commit(repo, {"b": "two\n"}, "two", 10)
    found = updates_rewrite.rewrite(repo, two, other)
    assert found and found["counterpart"] == other and found["replaced"] == 2       # told apart by the subject
    assert updates_rewrite.rewrite(repo, one, other)["counterpart"] == run(repo, "rev-parse", "rewritten~1")
    run(repo, "checkout", "-q", "-b", "mine", base)                     # the same second and subject, another file:
    mine = commit(repo, {"m": "1\n"}, "one", 10)                       # work of its own, not "one" rewritten
    assert updates_rewrite.rewrite(repo, mine, other) is None
    run(repo, "update-ref", updates_rewrite.safety_ref(two), base)
    run(repo, "checkout", "-q", "main")
    code, _ = updates_rewrite.follow(repo, two, other)
    assert code != 0 and run(repo, "rev-parse", "HEAD") == two                      # an unknown ref is never moved


def test_a_rewrite_that_changes_the_email_is_followed(github):
    """The owner's commits moved to his GitHub account's e-mail (2026-12-11): same names and dates, new e-mail."""
    copy, tmp = github["copy"], github["tmp"]
    old_head = run(copy, "rev-parse", "HEAD")
    rewrite_github(github["dev"], email="1+owner@users.noreply.github.com")
    target = release_three(github["dev"])
    found = updates.inspect(copy)
    assert found["state"] == updates.AVAILABLE and found["rewritten"] and found["can_update"], found["blockers"]
    assert run(copy, "log", "-1", "--format=%ae", found["rewrite"]["counterpart"]) == "1+owner@users.noreply.github.com"
    assert _apply(copy, tmp, target) == 0
    assert run(copy, "rev-parse", "HEAD") == target and run(copy, "rev-parse", updates_rewrite.safety_ref(old_head))

