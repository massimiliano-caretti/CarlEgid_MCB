"""
FEAT-2: `carlegid update` (integrations/cli/carlegid_cli/update.py) on real git repositories in a temporary folder:
an origin, the engine folder that follows it, a second clone that publishes new commits. Up to date: nothing to do;
--check lists the new commits and answers 10; local changes to tracked files or commits of its own refuse (never a
merge); the update fast-forwards, stops a running engine first and starts it again; changed requirements are named,
never installed; a signature that does not verify refuses under update.require_signed; once the engine folder's
config/allowed_signers lists a release key (SEC-4), an unsigned head refuses with the way out --allow-unsigned and a
head signed by that key (a throwaway key made in the test) is taken; not a git checkout: the package manager's job.
"""

from __future__ import annotations

import argparse
import io
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "integrations" / "cli"))
from carlegid_cli import update  # noqa: E402

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


def _git(folder: Path, *args: str) -> str:
    done = subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                           "-c", "commit.gpgsign=false", *args], cwd=folder, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return done.stdout


@pytest.fixture()
def repos(tmp_path):
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "--bare", "-b", "main", str(origin))
    engine = tmp_path / "engine"
    _git(tmp_path, "clone", "-q", str(origin), str(engine))
    for folder in ("engine", "scripts/launch", "requirements"):
        (engine / folder).mkdir(parents=True, exist_ok=True)
    (engine / "engine" / "core.py").write_text("x = 1\n")
    (engine / "requirements" / "engine.txt").write_text("fastapi\n")
    _git(engine, "add", "-A")
    _git(engine, "commit", "-q", "-m", "first")
    _git(engine, "push", "-q", "-u", "origin", "HEAD:main")
    other = tmp_path / "other"
    _git(tmp_path, "clone", "-q", str(origin), str(other))
    return engine, other


def _publish(other: Path, name: str, text: str, message: str) -> None:
    (other / name).parent.mkdir(parents=True, exist_ok=True)
    (other / name).write_text(text)
    _git(other, "add", "-A")
    _git(other, "commit", "-q", "-m", message)
    _git(other, "push", "-q", "origin", "HEAD:main")


def _run(engine, check=False, yes=True, running=True, config=None, allow_unsigned=False, stop=0, starts=(True,),
         client=None):
    """stop: the stop's exit code (3 = refused); starts: whether each start stays up."""
    out, err, calls, alive, starts = io.StringIO(), io.StringIO(), [], [running], list(starts)

    def launch(command):
        calls.append(command)
        if command == "status":
            return 0 if alive[0] else 1
        if command == "stop":
            alive[0] = alive[0] and stop != 0
            return stop
        alive[0] = starts.pop(0) if starts else True
        return 0

    code = update.cmd_update(argparse.Namespace(check=check, yes=yes, allow_unsigned=allow_unsigned), engine, out,
                             err, launch=launch, config=config or {}, client=client)
    return code, out.getvalue(), err.getvalue(), calls


def test_up_to_date_then_check_lists_the_new_commits(repos):
    engine, other = repos
    assert _run(engine)[0] == 0 and "Up to date" in _run(engine)[1]
    _publish(other, "engine/core.py", "x = 2\n", "faster turns")
    _publish(other, "requirements/engine.txt", "fastapi\nhttpx\n", "a new package")
    code, out, _, calls = _run(engine, check=True)
    assert code == update.EXIT_AVAILABLE and "2 new commit(s)" in out and "faster turns" in out
    assert "requirements/engine.txt" in out and "never done by the update" in out and calls == []
    assert update.NOT_CHECKED in out                                     # no release key listed: said, never silent
    assert (engine / "engine" / "core.py").read_text() == "x = 1\n"                    # --check changes nothing


def test_the_update_fast_forwards_and_restarts_a_running_engine(repos):
    engine, other = repos
    _publish(other, "engine/core.py", "x = 2\n", "faster turns")
    code, out, err, calls = _run(engine)
    assert code == 0, err
    assert (engine / "engine" / "core.py").read_text() == "x = 2\n" and [call for call in calls if call != "status"] == ["stop", "start"]
    assert "Updated to origin/main (1 commit(s))" in out
    _publish(other, "engine/core.py", "x = 3\n", "again")
    assert "start" not in _run(engine, running=False)[3]                               # stopped: not started


@pytest.mark.parametrize("running", [True, False])
def test_a_refused_stop_never_changes_the_code(repos, running):
    """running False: only the interface is down, so status says "not running" while the engine still chats."""
    engine, other = repos
    _publish(other, "engine/core.py", "x = 2\n", "new")
    code, out, err, calls = _run(engine, stop=update.STOP_BUSY, running=running)
    assert code == 1 and "did not stop" in err and "start" not in calls and "Updated" not in out
    assert (engine / "engine" / "core.py").read_text() == "x = 1\n"


def test_a_version_that_does_not_stay_up_is_undone(repos):
    engine, other = repos
    before = _git(engine, "rev-parse", "HEAD").strip()
    _publish(other, "engine/core.py", "broken\n", "broken")
    code, _, err, calls = _run(engine, starts=(False, True))
    assert code == 1 and "did not start" in err and f"back at {before[:12]}" in err
    assert (engine / "engine" / "core.py").read_text() == "x = 1\n" and calls.count("start") == 2
    assert _git(engine, "rev-parse", "HEAD").strip() == before


def test_local_changes_or_own_commits_refuse_and_nothing_moves(repos):
    engine, other = repos
    _publish(other, "engine/core.py", "x = 2\n", "new")
    (engine / "engine" / "core.py").write_text("x = mine\n")
    code, _, err, calls = _run(engine)
    assert code == 1 and "local changes" in err and calls == []
    _git(engine, "checkout", "--", "engine/core.py")
    (engine / "engine" / "mine.py").write_text("y = 1\n")
    _git(engine, "add", "-A")
    _git(engine, "commit", "-q", "-m", "my own")
    code, _, err, _ = _run(engine)
    assert code == 1 and "never merges" in err and (engine / "engine" / "core.py").read_text() == "x = 1\n"


def test_an_unsigned_head_refuses_when_signatures_are_required(repos):
    engine, other = repos
    _publish(other, "engine/core.py", "x = 2\n", "unsigned")
    code, _, err, _ = _run(engine, config={"update": {"require_signed": True}})
    assert code == 1 and "signature" in err


@pytest.mark.skipif(shutil.which("ssh-keygen") is None, reason="ssh-keygen is not installed")
def test_release_keys_in_the_engine_folder_make_the_signature_required(repos, tmp_path):
    engine, other = repos
    key = tmp_path / "keys" / "release"
    key.parent.mkdir()
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "test", "-f", str(key)], check=True)
    (other / "engine" / "app").mkdir(parents=True)
    shutil.copy(ROOT / "engine" / "app" / "release_signature.py", other / "engine" / "app")
    (other / "config").mkdir()
    (other / "config" / "allowed_signers").write_text(
        f'carlegid-release namespaces="git" {key.with_suffix(".pub").read_text()}')
    _publish(other, "engine/app/__init__.py", "", "the release keys")         # unsigned: the engine had no key yet
    assert _run(engine)[0] == 0 and (engine / "config" / "allowed_signers").is_file()
    _publish(other, "engine/core.py", "x = 2\n", "unsigned")
    code, out, err, calls = _run(engine)
    assert code == 1 and "carries no release signature" in err and "--allow-unsigned" in err and calls == []
    assert "Release signature: NOT verified (unsigned)" in out
    (other / "engine" / "core.py").write_text("x = 3\n")
    _git(other, "add", "-A")
    _git(other, "-c", "gpg.format=ssh", "-c", f"user.signingkey={key}", "commit", "-q", "-S", "-m", "signed")
    _git(other, "push", "-q", "origin", "HEAD:main")
    code, out, err, _ = _run(engine, check=True)
    assert code == update.EXIT_AVAILABLE and "Release signature: verified (carlegid-release, SHA256:" in out
    code, out, err, _ = _run(engine)
    assert code == 0, err
    assert (engine / "engine" / "core.py").read_text() == "x = 3\n"
    _publish(other, "engine/core.py", "x = 4\n", "unsigned again")
    code, _, err, _ = _run(engine, allow_unsigned=True)
    assert code == 0 and "WITHOUT a verified release signature" in err
    assert (engine / "engine" / "core.py").read_text() == "x = 4\n"


def test_a_folder_that_is_not_a_checkout(tmp_path):
    code, _, err, _ = _run(tmp_path)
    assert code == 1 and "package manager" in err
