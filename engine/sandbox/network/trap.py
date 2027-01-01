"""
The network trap around the programs the blocked user's work starts (WEB button red; the owner, 2026-12-18: always on
while the button is red). engine/core/platform/net_block.py hands every such program here (net_block.set_trap, wired
at start-up by engine/app/container.py; this module is imported at the first program started while the button is red):

  route(args, kwargs)   a sandbox without network (bubblewrap --unshare-net): run inside the trap (trap_runner.py) in
                        place of its empty namespace; a program whose command line goes online (net_argv.command:
                        curl, git push, pip install...): run inside the trap without network instead of being refused,
                        its command line remembered too. (args, kwargs) to start, or None: as it was (net_block then
                        refuses what goes online). The trap is a network namespace with no interface but its loopback:
                        nothing it does can leave this computer, its listeners only write down and answer empty.
  the certificates      <data_dir>/sandbox/net_trap/ (the folder of net_attempts' file)ca.pem and ca.key (0600, made once, never leaving this computer) and
                        bundle.pem (the system's authorities plus this one), bound over the system bundle inside the
                        sandbox only and named by SSL_CERT_FILE and the like: an HTTPS request is read in clear there,
                        and nowhere else does anything trust this authority.
  available()           unshare, ip and a nested bubblewrap work here (checked once): otherwise no trap (and the
                        programs keep the sandbox's empty namespace or net_block's refusal, as before)
Each run gets a token (net_attempts.mark_trap) so the tool loop can tell the model its replies were not real
(engine/agents/loop/net_guard.py).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from engine.core.platform import net_attempts, net_block

RUNNER = Path(__file__).with_name("trap_runner.py")
SYSTEM_BUNDLE = "/etc/ssl/certs/ca-certificates.crt"
CA_VARIABLES = ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "NODE_EXTRA_CA_CERTS", "GIT_SSL_CAINFO",
                "PIP_CERT", "AWS_CA_BUNDLE", "HTTPLIB2_CA_CERTS")
_lock = threading.Lock()
_state: dict[str, Any] = {"available": None, "ca": {}}


def available() -> bool:
    """unshare, ip and a nested bubblewrap work on this computer (checked once, a few milliseconds)."""
    if _state["available"] is None:
        _state["available"] = _probe()
    return bool(_state["available"])


def _probe() -> bool:
    from engine.sandbox.core.detection import bwrap_path

    unshare, ip, bwrap = shutil.which("unshare"), shutil.which("ip"), bwrap_path()
    if not (unshare and ip and bwrap and sys.platform.startswith("linux")):
        return False
    try:
        return subprocess.run([unshare, "-rn", "--", bwrap, "--dev-bind", "/", "/", "--unshare-user", "--uid",
                               str(os.getuid()), "--gid", str(os.getgid()), "--", "true"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


# -- the certificate authority ----------------------------------------------------------------------------------------

def authority() -> Path | None:
    """The folder with ca.pem, ca.key and bundle.pem (made once; None when it cannot be made)."""
    record = net_attempts.file_path()
    if record is None:
        return None
    folder = record.parent / "sandbox" / "net_trap"
    with _lock:
        if folder in _state["ca"]:
            return folder
        try:
            if not (folder / "ca.pem").is_file() or not (folder / "ca.key").is_file():
                _make_authority(folder)
            _bundle(folder)
            _prune(folder / "runs")
        except Exception:                               # no cryptography, a read-only disk: no trap for HTTPS
            return None
        _state["ca"][folder] = True
        return folder


def _make_authority(folder: Path) -> None:
    import datetime

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "CarlEgid network trap (this computer only)")])
    now = datetime.datetime.now(datetime.timezone.utc)
    certificate = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                   .serial_number(x509.random_serial_number())
                   .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=3650))
                   .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
                   .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True,
                                                content_commitment=False, key_encipherment=False, data_encipherment=False,
                                                key_agreement=False, encipher_only=False, decipher_only=False),
                                  critical=True)
                   .sign(key, hashes.SHA256()))
    secret = folder / "ca.key"
    descriptor = os.open(secret, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                       serialization.NoEncryption()))
    (folder / "ca.pem").write_bytes(certificate.public_bytes(serialization.Encoding.PEM))


def _prune(runs: Path, older_s: float = 3600.0) -> None:
    """The folders of runs that were killed before cleaning up after themselves (more than an hour old)."""
    if not runs.is_dir():
        return
    limit = time.time() - older_s
    for run in runs.iterdir():
        try:
            if run.stat().st_mtime < limit:
                shutil.rmtree(run, ignore_errors=True)
        except OSError:
            continue


def _bundle(folder: Path) -> None:
    """bundle.pem: the system's authorities plus the trap's, made again when the system's changed."""
    bundle, system = folder / "bundle.pem", Path(SYSTEM_BUNDLE)
    newest = max((folder / "ca.pem").stat().st_mtime, system.stat().st_mtime if system.is_file() else 0)
    if bundle.is_file() and bundle.stat().st_mtime >= newest:
        return
    own = (folder / "ca.pem").read_bytes()
    base = system.read_bytes() if system.is_file() else b""
    temporary = folder / f".bundle.{os.getpid()}.tmp"
    temporary.write_bytes(base.rstrip(b"\n") + b"\n" + own)
    os.replace(temporary, bundle)


# -- the programs -----------------------------------------------------------------------------------------------------

def _is_sandbox(words: list) -> bool:
    if not words or "--unshare-net" not in words:
        return False
    name = os.path.basename(str(words[0]))
    return name.startswith("bwrap") or name.endswith("bwrap-seccomp.sh")


def _inside(words: list[str], folder: Path) -> list[str]:
    """The sandbox's command with the trap's namespace in place of its empty one (net_unshare dropped), the program
    running as the user (its own user namespace) and trusting the trap's authority."""
    at = words.index("--unshare-net")
    extra = [] if "--unshare-user" in words else ["--unshare-user"]
    if "--uid" not in words:
        extra += ["--uid", str(os.getuid()), "--gid", str(os.getgid())]
    if Path(SYSTEM_BUNDLE).is_file():
        extra += ["--ro-bind", str(folder / "bundle.pem"), SYSTEM_BUNDLE]
        for name in CA_VARIABLES:
            extra += ["--setenv", name, SYSTEM_BUNDLE]
    return [*words[:at], *extra, *words[at + 1:]]


def route(args: Any, kwargs: dict) -> tuple[list[str], dict] | None:
    """(args, kwargs) of the program run inside the trap, or None (module docstring)."""
    if kwargs.get("executable") or not available():
        return None
    shell = bool(kwargs.get("shell"))
    if isinstance(args, (str, bytes, os.PathLike)):
        words = ["/bin/sh", "-c", os.fsdecode(args)] if shell else [os.fsdecode(args)]
    else:
        words = [os.fsdecode(word) if isinstance(word, (bytes, os.PathLike)) else str(word) for word in (args or [])]
        if shell:
            words = ["/bin/sh", "-c", " ".join(words)]
    if not words:
        return None
    if not _is_sandbox(words):
        from engine.core.platform import net_argv
        from engine.sandbox.core.plan import offline_prefix

        try:
            use = net_argv.command(words if len(words) != 1 else words[0])
        except Exception:
            return None
        prefix = offline_prefix() if use is not None else None
        if prefix is None:
            return None
        where = use.destinations[0] if use.destinations else ""
        net_attempts.record("program", user=net_block.acting_user(), host=net_argv.host_of(where) or where, url=where,
                            data=" ".join(words), detail=use.reason,
                            stopped="run inside the trap: no Internet, its connections answered locally")
        words = [*prefix, *words]
    folder, record = authority(), net_attempts.file_path()
    if folder is None or record is None:
        return None
    token = f"{time.time_ns()}-{os.getpid()}"
    context = {**net_attempts.current(), "user": net_block.acting_user() or "", "token": token}
    work = folder / "runs" / token
    command = [shutil.which("unshare") or "unshare", "-rn", "--", sys.executable, "-I", str(RUNNER),
               "--record", str(record), "--context", json.dumps(context, ensure_ascii=False), "--ca", str(folder),
               "--work", str(work), "--", *_inside(words, folder)]
    net_attempts.mark_trap(token)
    return command, {**kwargs, "shell": False}


__all__ = ["CA_VARIABLES", "RUNNER", "authority", "available", "route"]
