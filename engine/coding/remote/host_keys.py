"""
Host keys of the remote workspaces: is the server's key the one the owner knows?

  known     a key the server offers is in ~/.ssh/known_hosts (remote_workspace.known_hosts) or in CarlEgid's own
            data/ssh/known_hosts: the binding goes on (and the ssh client checks it again at every connection,
            StrictHostKeyChecking=yes);
  unknown   no key at all for that host: the binding stops and shows the key's SHA256 fingerprint; only the owner's
            explicit confirmation of THAT fingerprint (accept_host_key) writes it to data/ssh/known_hosts;
  mismatch  the host is known with other keys (or the offered key is @revoked): refused, never offered for
            acceptance (the owner fixes known_hosts by hand after checking the server).

The file format is OpenSSH's: comma-separated names, [host]:port for another port, |1|salt|hash hashed names,
wildcards and !negations, @revoked / @cert-authority markers (a certificate authority is not used here).
"""

from __future__ import annotations

import base64
import fnmatch
import hashlib
import hmac
import os
from dataclasses import dataclass
from pathlib import Path

KNOWN, UNKNOWN, MISMATCH = "known", "unknown", "mismatch"
PREFERRED_TYPES = ("ssh-ed25519", "ecdsa-sha2-nistp256", "ecdsa-sha2-nistp384", "ecdsa-sha2-nistp521", "rsa-sha2-512",
                   "ssh-rsa")


@dataclass(frozen=True)
class HostKey:
    key_type: str
    blob: str                       # base64 of the public key, as in known_hosts

    @property
    def fingerprint(self) -> str:
        return fingerprint(self.blob)


@dataclass(frozen=True)
class KeyCheck:
    status: str                     # known | unknown | mismatch
    offered: HostKey | None         # the key shown to the owner (the preferred type the server offered)

    @property
    def fingerprint(self) -> str:
        return self.offered.fingerprint if self.offered else ""


def fingerprint(blob: str) -> str:
    """OpenSSH's SHA256 fingerprint of a base64 public key ("SHA256:..." without padding)."""
    try:
        raw = base64.b64decode(blob.encode("ascii"), validate=True)
    except (ValueError, UnicodeEncodeError):
        return ""
    return "SHA256:" + base64.b64encode(hashlib.sha256(raw).digest()).decode("ascii").rstrip("=")


def entry_name(host: str, port: int) -> str:
    return host if port in (0, 22) else f"[{host}]:{port}"


# --------------------------------------------------------------------------- #
# Reading known_hosts
# --------------------------------------------------------------------------- #

def _name_matches(pattern: str, name: str) -> bool:
    if pattern.startswith("|1|"):
        try:
            _, _, salt, digest = pattern.split("|", 3)
            expected = hmac.new(base64.b64decode(salt), name.encode("utf-8"), hashlib.sha1).digest()
            return hmac.compare_digest(expected, base64.b64decode(digest))
        except (ValueError, TypeError):
            return False
    return fnmatch.fnmatchcase(name.lower(), pattern.lower())


def _names_match(field: str, name: str) -> bool:
    patterns = field.split(",")
    if any(p.startswith("!") and _name_matches(p[1:], name) for p in patterns):
        return False
    return any(not p.startswith("!") and _name_matches(p, name) for p in patterns)


def entries(files: list[Path], host: str, port: int) -> list[tuple[str, HostKey]]:
    """(marker, key) of every line naming the host ("" = a plain entry, "@revoked", "@cert-authority")."""
    name = entry_name(host, port)
    found: list[tuple[str, HostKey]] = []
    for path in files:
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue                                    # a missing file counts as empty
        for line in lines:
            words = line.split()
            if not words or words[0].startswith("#"):
                continue
            marker = words.pop(0) if words[0].startswith("@") else ""
            if len(words) >= 3 and _names_match(words[0], name):
                found.append((marker, HostKey(words[1], words[2])))
    return found


def check(files: list[Path], host: str, port: int, offered: list[HostKey]) -> KeyCheck:
    """known / unknown / mismatch of the keys a server offers against the known_hosts files."""
    shown = preferred(offered)
    listed = entries(files, host, port)
    revoked = {key for marker, key in listed if marker == "@revoked"}
    plain = {key for marker, key in listed if marker == ""}
    if any(key in revoked for key in offered):
        return KeyCheck(MISMATCH, shown)
    if any(key in plain for key in offered):
        return KeyCheck(KNOWN, shown)
    return KeyCheck(MISMATCH if plain else UNKNOWN, shown)


def preferred(keys: list[HostKey]) -> HostKey | None:
    ranked = sorted(keys, key=lambda k: PREFERRED_TYPES.index(k.key_type) if k.key_type in PREFERRED_TYPES else 99)
    return ranked[0] if ranked else None


def parse_scan(text: str) -> list[HostKey]:
    """The keys of `ssh-keyscan` output ("host type base64" lines; comments skipped)."""
    keys = []
    for line in text.splitlines():
        words = line.split()
        if len(words) >= 3 and not words[0].startswith("#") and fingerprint(words[2]):
            keys.append(HostKey(words[1], words[2]))
    return keys


# --------------------------------------------------------------------------- #
# The owner's acceptance
# --------------------------------------------------------------------------- #

def accept(path: Path, host: str, port: int, key: HostKey) -> None:
    """Appends the key the owner confirmed to CarlEgid's known_hosts (folder 700, file 600)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(descriptor, "a", encoding="utf-8") as handle:
        handle.write(f"{entry_name(host, port)} {key.key_type} {key.blob}\n")
