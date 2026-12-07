"""
Signed releases (SEC-4, owner 2026-12-01; docs/UPDATES.md, "Signed releases"): the head of GitHub's main carries an
SSH signature of the owner's release key, and the copies check it before they take it.

  config/allowed_signers   the release keys, in OpenSSH's allowed_signers format, committed in the repository:
                           `carlegid-release namespaces="git" ssh-ed25519 AAAA... CarlEgid release signing`
  required(root)           True when that file holds at least one key: until then the check is OFF (as before)
  verify(root, commit)     the commit's signature checked against the file (git verify-commit, OpenSSH): a dict
                           {required, verified, reason, principal, fingerprint, commit, detail}

NOT_CHECKED: the one line the installer, Settings > Updates and `carlegid update` show while the file lists no key (a
signature that is not checked is never silent).

reason: "off" (no key in the file), "verified", "unsigned" (no signature), "unknown_key" (signed, not by a listed
key), "invalid" (a signature that does not verify) or "error" (git or ssh-keygen could not check it). The file used is
always the one of THIS copy, never the incoming one: an update cannot bring its own key. The minimum trust is "fully"
(only a key listed in the file counts, whatever the git version or the user's git configuration says).

Used by Settings > Updates (engine/app/updates.py), `carlegid update` (integrations/cli/carlegid_cli/update.py), the
one-step installer (scripts/install/setup_carlegid.py) and the push check (scripts/ci/check_release_notes.py).
Standard library only: the installer loads it before CarlEgid's environments exist. It never creates or reads a
private key.
"""

from __future__ import annotations

import base64
import hashlib
import os
import re
import subprocess
from pathlib import Path

ALLOWED_SIGNERS = "config/allowed_signers"
NAMESPACE = "git"                                        # the namespace git signs commits and tags with
OFF, VERIFIED, UNSIGNED, UNKNOWN_KEY, INVALID, ERROR = "off", "verified", "unsigned", "unknown_key", "invalid", "error"
GIT_TIMEOUT_S = 30.0
GIT_ENV = {"GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C", "LANG": "C"}
KEY_TYPES = re.compile(r"^(ssh-(ed25519|rsa|dss)|ecdsa-sha2-\S+|sk-\S+@openssh\.com)$")
GOOD = re.compile(r'Good "git" signature for (?P<principal>.+?) with \S+ key (?P<fingerprint>SHA256:\S+)')
ANY_GOOD = re.compile(r'Good "git" signature with \S+ key (?P<fingerprint>SHA256:\S+)')
NOT_CHECKED = ("Release signature: not checked (config/allowed_signers has no release key yet; docs/UPDATES.md, "
               "Signed releases)")


def signers_path(root: Path) -> Path:
    return Path(root) / ALLOWED_SIGNERS


def key_lines(text: str) -> list[str]:
    """The lines of an allowed_signers text that are not comments or blank: any of them makes the check required
    (a line it cannot read counts too: the check fails closed, never open)."""
    return [line.strip() for line in text.splitlines() if line.strip() and not line.strip().startswith("#")]


def _read(path: Path) -> str:
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""


def required(root: Path, signers: Path | None = None) -> bool:
    return bool(key_lines(_read(signers or signers_path(root))))


def fingerprints(text: str) -> list[dict]:
    """[{principal, fingerprint}] of the keys of an allowed_signers text (SHA256 as ssh-keygen -l prints it)."""
    found = []
    for line in key_lines(text):
        words = line.split()
        for index, word in enumerate(words):
            if KEY_TYPES.match(word) and index + 1 < len(words):
                try:
                    blob = base64.b64decode(words[index + 1], validate=True)
                except ValueError:
                    break
                digest = base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip("=")
                found.append({"principal": words[0], "fingerprint": f"SHA256:{digest}"})
                break
    return found


def _git(root: Path, *args: str) -> tuple[int, str]:
    command = ["git", "-c", "core.fsmonitor=false", "-C", str(root), *args]
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=GIT_TIMEOUT_S,
                              stdin=subprocess.DEVNULL, env={**os.environ, **GIT_ENV})
    except FileNotFoundError:
        return -1, "git is not installed"
    except subprocess.TimeoutExpired:
        return -1, f"git {args[0]} took longer than {int(GIT_TIMEOUT_S)} s"
    except OSError as exc:
        return -1, str(exc)
    return done.returncode, f"{done.stdout}\n{done.stderr}".strip()


def _signature_header(root: Path, commit: str) -> tuple[bool, str]:
    """(read, the signature block of the commit object or "")."""
    code, text = _git(root, "cat-file", "commit", commit)
    if code != 0:
        return False, text
    header = text.split("\n\n", 1)[0]
    found = re.search(r"^gpgsig (.*(?:\n .*)*)", header, re.M)
    return True, found.group(1) if found else ""


def verify(root: Path, commit: str, signers: Path | None = None) -> dict:
    """The release signature of commit (a sha or a ref) against this copy's allowed_signers (see the module doc)."""
    path = Path(signers or signers_path(root))
    text = _read(path)
    answer = {"required": bool(key_lines(text)), "verified": False, "reason": OFF, "principal": "",
              "fingerprint": "", "commit": commit, "detail": "",
              "keys": [item["fingerprint"] for item in fingerprints(text)]}
    if not answer["required"]:
        return answer
    read, block = _signature_header(root, commit)
    if not read:
        return {**answer, "reason": ERROR, "detail": block.splitlines()[-1] if block else "git cat-file failed"}
    if not block:
        return {**answer, "reason": UNSIGNED}
    if "BEGIN SSH SIGNATURE" not in block:
        return {**answer, "reason": UNKNOWN_KEY, "detail": "signed with a non-SSH (GPG / X.509) key"}
    code, output = _git(root, "-c", f"gpg.ssh.allowedSignersFile={path.resolve()}", "-c", "gpg.minTrustLevel=fully",
                        "verify-commit", "--raw", commit)
    good = GOOD.search(output)
    if code == 0 and good:
        return {**answer, "verified": True, "reason": VERIFIED, "principal": good.group("principal").strip(),
                "fingerprint": good.group("fingerprint")}
    unknown = ANY_GOOD.search(output)
    if unknown or "No principal matched" in output:
        return {**answer, "reason": UNKNOWN_KEY, "fingerprint": unknown.group("fingerprint") if unknown else ""}
    last = [line for line in output.splitlines() if line.strip()]
    detail = last[-1][:300] if last else f"git verify-commit exited with {code}"
    if code == -1 or re.search(r"ssh-keygen|cannot run|not found|unsupported|unknown option", output, re.I):
        return {**answer, "reason": ERROR, "detail": detail}
    return {**answer, "reason": INVALID, "detail": detail}


__all__ = ["ALLOWED_SIGNERS", "ERROR", "INVALID", "NAMESPACE", "NOT_CHECKED", "OFF", "UNKNOWN_KEY", "UNSIGNED",
           "VERIFIED", "fingerprints", "key_lines", "required", "signers_path", "verify"]
