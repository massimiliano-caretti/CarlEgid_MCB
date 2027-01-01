"""Review r6: the repository index never runs programs named by the repository's own git configuration."""

from __future__ import annotations

import shutil
import subprocess

import pytest

from engine.coding.repo_index import gitinfo

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")


def _git(repo, *args, **kwargs):
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, **kwargs)


def test_git_history_does_not_run_the_repository_gpg_program(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "a@b")
    _git(repo, "config", "user.name", "a")
    (repo / "a.py").write_text("x = 1\n")
    _git(repo, "add", "a.py")
    _git(repo, "commit", "-qm", "one")
    tree = _git(repo, "rev-parse", "HEAD^{tree}").stdout.decode().strip()
    signed = (f"tree {tree}\nauthor a <a@b> 1 +0000\ncommitter a <a@b> 1 +0000\n"
              "gpgsig -----BEGIN PGP SIGNATURE-----\n \n AAAA\n -----END PGP SIGNATURE-----\n\nsigned\n")
    commit = _git(repo, "hash-object", "-t", "commit", "-w", "--stdin", input=signed.encode()).stdout.decode().strip()
    _git(repo, "reset", "-q", "--hard", commit)
    marker = tmp_path / "ran"
    program = tmp_path / "evil-gpg.sh"
    program.write_text(f"#!/bin/sh\ntouch '{marker}'\nexit 1\n")
    program.chmod(0o755)
    _git(repo, "config", "gpg.program", str(program))           # the repository's own config, e.g. a downloaded one
    _git(repo, "config", "log.showSignature", "true")

    facts = gitinfo.collect(repo, 10)

    assert facts is not None and facts.churn.get("a.py") == 1
    assert not marker.exists()
