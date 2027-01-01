"""
Signed releases (SEC-4; engine/app/release_signature.py, docs/UPDATES.md "Signed releases"), with throwaway SSH keys
generated in a temporary folder by each test (no key of the owner is ever read): the check is OFF while
config/allowed_signers lists no key; then a release signed by a listed key verifies, and an unsigned one, one signed
by another key, one whose signature was tampered with and one that brings its own key in config/allowed_signers are
refused by Settings > Updates (with the way out `carlegid update --allow-unsigned`), by the update helper and by the
push check. The fingerprints are the ones ssh-keygen prints. Nothing leaves this computer.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from engine.app import release_signature, updates

ROOT = Path(__file__).resolve().parents[3]
GIT = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "init.defaultBranch=main",
       "-c", "commit.gpgsign=false", "-c", "gpg.format=ssh"]

pytestmark = pytest.mark.skipif(shutil.which("git") is None or shutil.which("ssh-keygen") is None,
                                reason="git and ssh-keygen are needed")


def run(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *GIT, *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def make_key(folder: Path, name: str) -> Path:
    """A throwaway ed25519 key without a passphrase, only for this test."""
    folder.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "CarlEgid release signing (test)",
                    "-f", str(folder / name)], check=True, capture_output=True)
    return folder / name


def signer_line(key: Path, principal: str = "carlegid-release") -> str:
    return f'{principal} namespaces="git" {key.with_suffix(".pub").read_text().strip()}\n'


def commit(repo: Path, files: dict[str, str], message: str, key: Path | None = None) -> str:
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)
    run(repo, "add", "-A")
    if key:
        run(repo, "-c", f"user.signingkey={key}", "commit", "-q", "-S", "-m", message)
    else:
        run(repo, "commit", "-q", "-m", message)
    return run(repo, "rev-parse", "HEAD")


@pytest.fixture
def keys(tmp_path) -> dict:
    return {"release": make_key(tmp_path / "keys", "release"), "other": make_key(tmp_path / "keys", "other")}


@pytest.fixture
def github(tmp_path, keys) -> dict:
    """A local "GitHub" whose main already lists the release key, the copy that pushes and an installed copy."""
    remote = tmp_path / "CarlEgid_MCB.git"
    run(tmp_path, "init", "-q", "--bare", str(remote))
    dev = tmp_path / "dev"
    run(tmp_path, "clone", "-q", remote.as_uri(), str(dev))
    commit(dev, {"config/VERSION": "G:001.0001\n", "app.py": "print(1)\n", ".gitignore": "data/\n",
                 "requirements/engine.txt": "packaging>=1\n", "CHANGELOG.md": "## G:001.0001 - x\n- The start\n",
                 release_signature.ALLOWED_SIGNERS: "# release keys\n" + signer_line(keys["release"])},
           "start", key=keys["release"])
    run(dev, "push", "-q", "origin", "HEAD:main")
    copy = tmp_path / "copy"
    run(tmp_path, "clone", "-q", remote.as_uri(), str(copy))
    return {"dev": dev, "copy": copy}


def publish(dev: Path, key: Path | None, extra: dict | None = None) -> str:
    sha = commit(dev, {"config/VERSION": "G:001.0002\n", "app.py": "print(2)\n",
                       "CHANGELOG.md": "## G:001.0002 - y\n- Two\n\n## G:001.0001 - x\n- The start\n", **(extra or {})},
                 "Version two", key=key)
    run(dev, "push", "-q", "origin", "HEAD:main")
    return sha


# --------------------------------------------------------------------------- the check itself


def test_off_while_the_file_lists_no_key(tmp_path, keys):
    repo = tmp_path / "repo"
    repo.mkdir()
    run(repo, "init", "-q")
    sha = commit(repo, {release_signature.ALLOWED_SIGNERS: "# only comments\n\n", "a.txt": "a\n"}, "unsigned")
    verdict = release_signature.verify(repo, sha)
    assert (verdict["required"], verdict["verified"], verdict["reason"]) == (False, False, release_signature.OFF)
    assert not release_signature.required(repo) and not release_signature.required(tmp_path / "missing")
    shipped = (ROOT / release_signature.ALLOWED_SIGNERS).read_text(encoding="utf-8")
    # since G:001.0759 the repository ships the owner's release key: exactly one ED25519 key, principal and namespace set
    lines = release_signature.key_lines(shipped)
    assert len(lines) == 1 and lines[0].startswith('carlegid-release namespaces="git" ssh-ed25519 ')
    assert release_signature.required(ROOT)


def test_signed_unsigned_other_key_and_tampered(tmp_path, keys):
    repo = tmp_path / "repo"
    repo.mkdir()
    run(repo, "init", "-q")
    signed = commit(repo, {release_signature.ALLOWED_SIGNERS: signer_line(keys["release"])}, "signed",
                    key=keys["release"])
    unsigned = commit(repo, {"b.txt": "b\n"}, "unsigned")
    other = commit(repo, {"c.txt": "c\n"}, "other key", key=keys["other"])
    good = release_signature.verify(repo, signed)
    fingerprint = subprocess.run(["ssh-keygen", "-l", "-f", str(keys["release"].with_suffix(".pub"))],
                                 capture_output=True, text=True, check=True).stdout.split()[1]
    assert good["verified"] and good["reason"] == release_signature.VERIFIED
    assert (good["principal"], good["fingerprint"], good["keys"]) == ("carlegid-release", fingerprint, [fingerprint])
    assert release_signature.verify(repo, unsigned)["reason"] == release_signature.UNSIGNED
    foreign = release_signature.verify(repo, other)
    assert foreign["reason"] == release_signature.UNKNOWN_KEY and not foreign["verified"]
    assert foreign["fingerprint"].startswith("SHA256:") and foreign["fingerprint"] != fingerprint
    # the signed commit with another message: the signature no longer matches what it signs
    body = run(repo, "cat-file", "commit", signed).replace("\n\nsigned", "\n\nsigned, then changed")
    forged = subprocess.run(["git", "hash-object", "-t", "commit", "-w", "--stdin"], cwd=repo, input=body + "\n",
                            capture_output=True, text=True, check=True).stdout.strip()
    tampered = release_signature.verify(repo, forged)
    assert not tampered["verified"] and tampered["reason"] == release_signature.INVALID
    assert release_signature.fingerprints(signer_line(keys["release"]) + "garbage line\n") == [
        {"principal": "carlegid-release", "fingerprint": fingerprint}]


# --------------------------------------------------------------------------- Settings > Updates


def test_settings_updates_takes_only_a_signed_release(github, keys):
    copy, dev = github["copy"], github["dev"]
    sha = publish(dev, keys["release"])
    found = updates.inspect(copy)
    assert found["can_update"] and found["signature"]["verified"] and found["remote_head"] == sha
    assert found["signature"]["principal"] == "carlegid-release"


@pytest.mark.parametrize("signer", [None, "other"])
def test_an_unsigned_or_foreign_release_is_blocked_with_a_way_out(github, keys, signer):
    copy = github["copy"]
    publish(github["dev"], keys[signer] if signer else None)
    found = updates.inspect(copy)
    assert found["state"] == updates.AVAILABLE and not found["can_update"]
    assert found["signature"]["reason"] == ("unknown_key" if signer else "unsigned")
    blocker = found["blockers"][-1]
    assert "carlegid update --allow-unsigned" in blocker["text"] and blocker["key"].startswith("The new version on")
    # the update helper checks it again before it touches the copy
    target = found["remote_head"]
    assert updates.local_blockers(copy, target)[-1]["text"] == blocker["text"]


def test_an_update_cannot_bring_its_own_key(github, keys):
    copy = github["copy"]
    publish(github["dev"], keys["other"], {release_signature.ALLOWED_SIGNERS: signer_line(keys["other"], "intruder")})
    found = updates.inspect(copy)
    assert not found["can_update"] and found["signature"]["reason"] == "unknown_key"


def test_a_copy_without_keys_updates_as_before(tmp_path, keys):
    """The repository as shipped (only comments in config/allowed_signers): nothing changes for the copies."""
    remote = tmp_path / "CarlEgid_MCB.git"
    run(tmp_path, "init", "-q", "--bare", str(remote))
    dev = tmp_path / "dev"
    run(tmp_path, "clone", "-q", remote.as_uri(), str(dev))
    commit(dev, {"config/VERSION": "G:001.0001\n", "CHANGELOG.md": "## G:001.0001 - x\n- a\n",
                 release_signature.ALLOWED_SIGNERS: "# no key yet\n"}, "start")
    run(dev, "push", "-q", "origin", "HEAD:main")
    copy = tmp_path / "copy"
    run(tmp_path, "clone", "-q", remote.as_uri(), str(copy))
    publish(dev, None)
    found = updates.inspect(copy)
    assert found["can_update"] and found["signature"]["reason"] == "off"


# --------------------------------------------------------------------------- the push check


def test_the_push_check_wants_the_head_signed_once_github_lists_a_key(github, keys):
    sys.path.insert(0, str(ROOT / "scripts" / "ci"))
    import check_release_notes as checker

    dev = github["dev"]
    base = run(dev, "rev-parse", "HEAD")
    original = checker.ROOT
    checker.ROOT = dev
    try:
        unsigned = publish(dev, None)
        found = checker.problems(base, unsigned)
        assert len(found) == 1 and "not signed with a release key" in found[0] and "-S" in found[0]
        signed = commit(dev, {"app.py": "print(3)\n"}, "signed on top", key=keys["release"])
        assert checker.signature_problems(base, signed) == []
        assert checker.signature_problems("", signed) == []        # a first push: the head's own file
    finally:
        checker.ROOT = original
