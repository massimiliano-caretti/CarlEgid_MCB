"""
SEC-3: a seccomp filter around every bubblewrap sandbox, without libseccomp: a small classic-BPF program of our own
that answers EPERM to the system calls a sandboxed program never needs and that widen the kernel's attack surface
(the list of Docker's default profile: kernel modules, kexec, the keyring, bpf, perf events, userfaultfd, io_uring,
the new mount API, the system clock, reboot, swap, quotas, open_by_handle_at...). Another ABI than this machine's
(i386 and x32 on x86_64, whose numbers would slip past the list) gets EPERM for every call. agent.sandbox_seccomp
(on) switches it.

How it reaches every sandbox without touching the dozens of places that build or extend a bubblewrap command: the
first word of the prefix (the bwrap program) becomes `launcher()`, a two-line shell script that opens the compiled
filter on file descriptor 3 and runs the real bwrap with `--seccomp 3` before every other option, so options appended
after the prefix keep working. The script and the filter live in <data_dir>/sandbox (0700), rewritten when they
change; the first use runs a sandboxed `true` through them, and a failure falls back to plain bubblewrap with one
warning (the sandbox never stops working because of the filter).

SBX-IPC-2: the same launcher runs bubblewrap through ipc_scope's Landlock program when it works here (no host
abstract socket reachable, network on too). With the filter off or unsupported the launcher is bwrap-scoped.sh, the
scope only; with neither, bwrap itself.

  program(arch)              the filter as bytes (struct sock_filter[]), for x86_64 or aarch64 (another: None)
  launcher(bwrap, enabled)   the script's path (filter when enabled and working, scope when working), else bwrap
"""

from __future__ import annotations

import logging
import os
import platform
import struct
import subprocess
import threading
from pathlib import Path

logger = logging.getLogger(__name__)

AUDIT_ARCH = {"x86_64": 0xC000003E, "aarch64": 0xC00000B7}
RET_ALLOW, RET_ERRNO, EPERM = 0x7FFF0000, 0x00050000, 1
LD_ABS, JEQ, JGE, RET = 0x20, 0x15, 0x35, 0x06          # BPF_LD|W|ABS, JMP|JEQ|K, JMP|JGE|K, RET|K
NR, ARCH = 0, 4                                        # offsets in struct seccomp_data
X32_BIT = 0x40000000

# Denied system calls by name, with their numbers per architecture (absent: not on that architecture)
DENIED = {
    "acct": (163, 89), "add_key": (248, 217), "adjtimex": (159, 171), "bpf": (321, 280),
    "clock_adjtime": (305, 266), "clock_settime": (227, 112), "create_module": (174, None),
    "delete_module": (176, 106), "fanotify_init": (300, 262), "finit_module": (313, 273), "fsconfig": (431, 431),
    "fsmount": (432, 432), "fsopen": (430, 430), "fspick": (433, 433), "get_kernel_syms": (177, None),
    "init_module": (175, 105), "io_uring_enter": (426, 426), "io_uring_register": (427, 427),
    "io_uring_setup": (425, 425), "ioperm": (173, None), "iopl": (172, None), "kexec_file_load": (320, 294),
    "kexec_load": (246, 104), "keyctl": (250, 219), "lookup_dcookie": (212, 18), "mount": (165, 40),
    "mount_setattr": (442, 442), "move_mount": (429, 429), "name_to_handle_at": (303, 264), "nfsservctl": (180, 42),
    "open_by_handle_at": (304, 265), "open_tree": (428, 428), "perf_event_open": (298, 241), "pivot_root": (155, 41),
    "query_module": (178, None), "quotactl": (179, 60), "reboot": (169, 142), "request_key": (249, 218),
    "setdomainname": (171, 162), "sethostname": (170, 161), "settimeofday": (164, 170), "swapoff": (168, 225),
    "swapon": (167, 224), "_sysctl": (156, None), "umount2": (166, 39), "uselib": (134, None),
    "userfaultfd": (323, 282), "ustat": (136, None), "vhangup": (153, 58),
}
FOLDER = "sandbox"

_lock = threading.Lock()
_ready: dict[str, str] = {}                             # bwrap path + enabled -> the launcher (or bwrap)


def _instruction(code: int, jt: int, jf: int, k: int) -> bytes:
    return struct.pack("<HBBI", code, jt, jf, k & 0xFFFFFFFF)


def numbers(arch: str) -> list[int]:
    column = 0 if arch == "x86_64" else 1
    return sorted({entry[column] for entry in DENIED.values() if entry[column] is not None})


def program(arch: str | None = None) -> bytes | None:
    """The compiled filter for this machine (or `arch`); None where its numbers are not known here."""
    arch = arch or platform.machine()
    if arch not in AUDIT_ARCH:
        return None
    denied = numbers(arch)
    body = [_instruction(LD_ABS, 0, 0, ARCH), _instruction(JEQ, 1, 0, AUDIT_ARCH[arch]),
            _instruction(RET, 0, 0, RET_ERRNO | EPERM), _instruction(LD_ABS, 0, 0, NR)]
    checks = ([("ge", X32_BIT)] if arch == "x86_64" else []) + [("eq", number) for number in denied]
    # every check jumps to the EPERM return after the final ALLOW: jt = distance to it
    for index, (kind, value) in enumerate(checks):
        remaining = len(checks) - index - 1
        body.append(_instruction(JGE if kind == "ge" else JEQ, remaining + 1, 0, value))
    body += [_instruction(RET, 0, 0, RET_ALLOW), _instruction(RET, 0, 0, RET_ERRNO | EPERM)]
    return b"".join(body)


def _quote(path: str) -> str:
    return "'" + path.replace("'", "'\\''") + "'"


def _folder() -> Path:
    from engine.core.settings import get_settings

    folder = Path(get_settings().paths.data_dir) / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    os.chmod(folder, 0o700)
    return folder


def _write(path: Path, data: bytes, mode: int) -> None:
    if path.is_file() and path.read_bytes() == data:
        return
    temporary = path.with_name(f".{path.name}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(data)
    os.chmod(temporary, mode)
    os.replace(temporary, path)


def _self_test(script: Path) -> str:
    """'' when a sandboxed `true` runs through the launcher, else the error."""
    try:
        done = subprocess.run([str(script), "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--unshare-pid",
                               "true"], capture_output=True, timeout=10)
    except (OSError, subprocess.SubprocessError) as exc:
        return f"its self-test could not run: {exc}"
    if done.returncode != 0:
        error = done.stderr.decode(errors="replace") if isinstance(done.stderr, bytes) else str(done.stderr or "")
        return f"its self-test failed ({error[:200]})"
    return ""


def _prepare(bwrap: str, enabled: bool) -> str:
    from engine.sandbox.core import ipc_scope

    scope = ipc_scope.helper(bwrap)                         # SBX-IPC-2: None without the Landlock scope here
    runner = f"{_quote(scope)} {_quote(bwrap)}" if scope else _quote(bwrap)
    compiled = program() if enabled else None
    if enabled and compiled is None:
        logger.info("Sandbox seccomp filter: no system call table for %s here, bubblewrap without it",
                    platform.machine())
    folder = _folder() if compiled is not None or scope else None
    if compiled is not None and folder is not None:
        bpf = folder / f"seccomp-{platform.machine()}.bpf"
        script = folder / "bwrap-seccomp.sh"
        _write(bpf, compiled, 0o600)
        _write(script, ("#!/bin/sh\n# SEC-3 (engine/sandbox/core/seccomp.py): bubblewrap with CarlEgid's seccomp filter"
                        f"{' and Landlock scope' if scope else ''}\n"
                        f"exec 3< {_quote(str(bpf))} || exit 125\nexec {runner} --seccomp 3 \"$@\"\n").encode(), 0o700)
        problem = _self_test(script)
        if not problem:
            return str(script)
        logger.warning("Sandbox seccomp filter not used: %s", problem)
    if scope and folder is not None:
        script = folder / "bwrap-scoped.sh"
        _write(script, ("#!/bin/sh\n# SBX-IPC-2 (engine/sandbox/core/ipc_scope.py): bubblewrap under the Landlock "
                        f"scope\nexec {runner} \"$@\"\n").encode(), 0o700)
        problem = _self_test(script)
        if not problem:
            return str(script)
        logger.warning("Sandbox Landlock scope not used: %s", problem)
    return bwrap


def launcher(bwrap: str | None, enabled: bool = True) -> str | None:
    """What a bubblewrap prefix starts with: the launcher with the filter (enabled) and the scope, or bwrap itself."""
    if not bwrap:
        return bwrap
    key = f"{bwrap}\0{bool(enabled)}"
    with _lock:
        known = _ready.get(key)
        if known is None or (known != bwrap and not Path(known).is_file()):      # gone (another data folder)
            try:
                _ready[key] = _prepare(bwrap, bool(enabled))
            except OSError as exc:                     # the data folder cannot be written: plain bubblewrap
                logger.warning("Sandbox seccomp filter not used: %s", exc)
                _ready[key] = bwrap
        return _ready[key]


def forget() -> None:
    """Tests: prepare again at the next use (another data folder)."""
    from engine.sandbox.core import ipc_scope

    with _lock:
        _ready.clear()
    ipc_scope.forget()


__all__ = ["DENIED", "launcher", "numbers", "program"]
