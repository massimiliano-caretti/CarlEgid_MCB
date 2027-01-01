"""
SBX-IPC-2: no sandboxed program connects to the host's abstract Unix sockets. An abstract socket (a name starting
with a zero byte, e.g. Xwayland's @/tmp/.X11-unix/X0) has no file to hide: it lives in the network namespace, so a run
WITH network (which shares the host's namespace) could connect to every one of them. Landlock's scope
LANDLOCK_SCOPE_ABSTRACT_UNIX_SOCKET (ABI 6, Linux 6.12) closes them: a process in the scoped domain may connect only to
abstract sockets made inside the same domain (the run's own still work), never to the host's.

How it is applied, without a dependency, a compiler or a download: `bwrap-scope`, a tiny static program of our own
(the machine code below, as the seccomp filter of seccomp.py is our own bytes) that sets no_new_privs, creates a
ruleset that handles no file or network access but scopes abstract sockets, restricts itself and runs its arguments
(`bwrap-scope /usr/bin/bwrap <options>`). The scope is inherited by bubblewrap and everything it starts; bubblewrap's
mounts and namespaces still work (a ruleset that handles no file access leaves mount() alone). A failing step stops
the run with exit 126 (never a silent run without the scope); a program that cannot be started, 127.

It reaches every bubblewrap launch through seccomp.launcher(): its script runs bubblewrap through this program (and
a run with the seccomp filter off gets a launcher with the scope only). The program is written in <data_dir>/sandbox
(0700) and used only after a real test: a sandboxed connect to an abstract socket this engine listens on must be
refused by Landlock (EPERM) with bubblewrap working. A kernel without the scope (Landlock ABI < 6, or Landlock off), a
processor without our machine code, or a failed test: no scope, today's behaviour, reported by status() and in the
sandbox self-test (Settings > Security, "Host abstract sockets unreachable").

  program(arch)    the static program as bytes (x86_64, aarch64; another processor: None)
  abi()            the kernel's Landlock ABI version (0: none)
  helper(bwrap)    the tested program's path, or None
  status()         {"state": on | unsupported | failed | unknown, "abi": n, "detail": ...}
"""

from __future__ import annotations

import logging
import platform
import socket
import struct
import subprocess
import sys
import threading
import uuid
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

SCOPE_ABI = 6                       # the first Landlock ABI with LANDLOCK_SCOPE_ABSTRACT_UNIX_SOCKET
CREATE_RULESET, RULESET_VERSION = 444, 1                # same number on every processor (the unified table)
NAME = "bwrap-scope"                # starts with "bwrap": the readers of a prefix's first word recognise it
STATE_ON, STATE_UNSUPPORTED, STATE_FAILED, STATE_UNKNOWN = "on", "unsupported", "failed", "unknown"

# The machine code (assembled once with GNU as / llvm-mc; the listing is the source, the bytes are checked against
# it by tests/unit/sandbox/core/test_ipc_scope.py when an assembler is installed). The process starts with argc at
# the stack pointer, then argv[], a NULL, envp[]:
#
#   rsp/sp -> argc                     prctl(PR_SET_NO_NEW_PRIVS=38, 1, 0, 0, 0)        != 0 -> refuse
#                                      fd = landlock_create_ruleset(&attr, 24, 0)       <  0 -> refuse
#                                      landlock_restrict_self(fd, 0)                    != 0 -> refuse
#                                      close(fd)
#                                      argc < 2 -> noexec; execve(argv[1], &argv[1], envp)    -> noexec
#   noexec: write(2, msg_exec, 46); exit_group(127)      refuse: write(2, msg_scope, 53); exit_group(126)
#   attr: struct landlock_ruleset_attr {handled_access_fs 0, handled_access_net 0, scoped 1 (abstract sockets)}
#
# x86_64 (syscalls: prctl 157, create_ruleset 444, restrict_self 446, close 3, execve 59, write 1, exit_group 231):
#   mov rbx,rsp; mov eax,157; mov edi,38; mov esi,1; xor edx,edx; xor r10d,r10d; xor r8d,r8d; syscall
#   test rax,rax; jnz refuse; lea rdi,[rip+attr]; mov esi,24; xor edx,edx; mov eax,444; syscall
#   test rax,rax; js refuse; mov r12,rax; mov rdi,rax; xor esi,esi; mov eax,446; syscall; test rax,rax; jnz refuse
#   mov rdi,r12; mov eax,3; syscall; mov rcx,[rbx]; cmp rcx,2; jl noexec; lea rsi,[rbx+16]; mov rdi,[rsi]
#   lea rdx,[rbx+rcx*8+16]; mov eax,59; syscall
#   noexec: lea rsi,[rip+msg_exec]; mov edx,46; mov r13d,127; jmp report
#   refuse: lea rsi,[rip+msg_scope]; mov edx,53; mov r13d,126
#   report: mov edi,2; mov eax,1; syscall; mov edi,r13d; mov eax,231; syscall
# aarch64 (prctl 167, create_ruleset 444, restrict_self 446, close 57, execve 221, write 64, exit_group 94):
#   mov x19,sp; mov x0,#38; mov x1,#1; mov x2,#0; mov x3,#0; mov x4,#0; mov x8,#167; svc #0; cbnz x0,refuse
#   adr x0,attr; mov x1,#24; mov x2,#0; mov x8,#444; svc #0; tbnz x0,#63,refuse; mov x20,x0; mov x1,#0
#   mov x8,#446; svc #0; cbnz x0,refuse; mov x0,x20; mov x8,#57; svc #0; ldr x9,[x19]; cmp x9,#2; b.lt noexec
#   add x1,x19,#16; ldr x0,[x1]; add x2,x19,x9,lsl #3; add x2,x2,#16; mov x8,#221; svc #0
#   noexec: adr x1,msg_exec; mov x2,#46; mov x21,#127; b report
#   refuse: adr x1,msg_scope; mov x2,#53; mov x21,#126
#   report: mov x0,#2; mov x8,#64; svc #0; mov x0,x21; mov x8,#94; svc #0; .balign 8
MESSAGES = (b"bwrap-scope: the Landlock scope could not be applied\n"
            b"bwrap-scope: the program could not be started\n")
ATTR = struct.pack("<QQQ", 0, 0, 1)
CODE = {
    "x86_64": bytes.fromhex(
        "4889e3b89d000000bf26000000be0100000031d24531d24531c00f054885c07568488d3d89000000be1800000031d2b8bc010000"
        "0f054885c0784e4989c44889c731f6b8be0100000f054885c0753a4c89e7b8030000000f05488b0b4883f9027c13488d7310488b"
        "3e488d54cb10b83b0000000f05488d3582000000ba2e00000041bd7f000000eb12488d3539000000ba3500000041bd7e000000bf"
        "02000000b8010000000f054489efb8e70000000f05"),
    "aarch64": bytes.fromhex(
        "f3030091c00480d2210080d2020080d2030080d2040080d2e81480d2010000d4800300b5a0040010010380d2020080d2883780d2"
        "010000d4c002f8b7f40300aa010080d2c83780d2010000d4200200b5e00314aa280780d2010000d4690240f93f0900f1eb000054"
        "61420091200040f9620e098b42400091a81b80d2010000d421040030c20580d2f50f80d20400001401020010a20680d2d50f80d2"
        "400080d2080880d2010000d4e00315aac80b80d2010000d41f2003d5"),
}
# ELF machine number and segment alignment (64 KiB on aarch64: kernels with 64 KiB pages load it too)
MACHINE = {"x86_64": (62, 0x1000), "aarch64": (183, 0x10000)}
BASE = 0x400000
HEADERS = 64 + 56                                      # the ELF header and its one program header

# The real test: a connect to an abstract socket of this engine from a sandboxed Python, under the scope
PROBE = """import socket, sys
s = socket.socket(socket.AF_UNIX)
try:
    s.connect("\\0" + sys.argv[1]); print("connected")
except OSError as e:
    print("refused", e.errno)
"""

_lock = threading.Lock()
_ready: dict[str, str | None] = {}                    # bwrap path -> the tested program (None: no scope)
_status: dict[str, Any] = {}


def program(arch: str | None = None) -> bytes | None:
    """The static ELF program for this processor (or `arch`); None where we have no machine code."""
    arch = arch or platform.machine()
    if arch not in CODE:
        return None
    machine, align = MACHINE[arch]
    body = CODE[arch] + ATTR + MESSAGES
    size = HEADERS + len(body)
    header = struct.pack("<4sBBBBB7xHHIQQQIHHHHHH", b"\x7fELF", 2, 1, 1, 0, 0, 2, machine, 1, BASE + HEADERS, 64, 0, 0,
                         64, 56, 1, 0, 0, 0)
    segment = struct.pack("<IIQQQQQQ", 1, 5, 0, BASE, BASE, size, size, align)       # PT_LOAD, read + execute
    return header + segment + body


def abi() -> int:
    """The kernel's Landlock ABI version (landlock_create_ruleset(NULL, 0, VERSION)); 0 without Landlock."""
    if not sys.platform.startswith("linux"):
        return 0
    try:
        import ctypes

        libc = ctypes.CDLL(None, use_errno=True)
        version = int(libc.syscall(CREATE_RULESET, None, 0, RULESET_VERSION))
    except (OSError, AttributeError, ValueError):
        return 0
    return max(version, 0)


def _set_status(state: str, version: int, detail: str) -> None:
    _status.clear()
    _status.update(state=state, abi=version, detail=detail)


def status() -> dict[str, Any]:
    """Whether bubblewrap runs under the scope here: on | unsupported (kernel, processor) | failed | unknown."""
    with _lock:
        return dict(_status) if _status else {"state": STATE_UNKNOWN, "abi": 0, "detail": "not prepared yet"}


def _test(path: str, bwrap: str) -> str:
    """'' when a sandboxed connect to this engine's abstract socket is refused by Landlock, else why not."""
    name = f"carlegid-scope-test-{uuid.uuid4().hex}"
    server = socket.socket(socket.AF_UNIX)
    try:
        server.bind("\0" + name)
        server.listen(1)
        done = subprocess.run([path, bwrap, "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs",
                               "/tmp", "--unshare-pid", "--die-with-parent", "--new-session", sys.executable, "-I",
                               "-S", "-c", PROBE, name], capture_output=True, text=True, timeout=20,
                              stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as exc:
        return f"its test could not run ({exc.__class__.__name__})"
    finally:
        server.close()
    answer = done.stdout.strip()
    if done.returncode != 0 or answer != "refused 1":
        return f"its test answered {answer or '-'!r} (exit {done.returncode}: {done.stderr.strip()[:160]})"
    return ""


def _prepare(bwrap: str) -> str | None:
    version = abi()
    compiled = program()
    if version < SCOPE_ABI:
        _set_status(STATE_UNSUPPORTED, version, f"Landlock ABI {version} (the abstract-socket scope needs {SCOPE_ABI},"
                                                f" Linux 6.12)" if version else "Landlock is not available here")
        return None
    if compiled is None:
        _set_status(STATE_UNSUPPORTED, version, f"no scope program for this processor ({platform.machine()})")
        return None
    from engine.sandbox.core.seccomp import _folder, _write

    path = _folder() / NAME
    _write(path, compiled, 0o700)
    problem = _test(str(path), bwrap)
    if problem:
        logger.warning("Sandbox: host abstract sockets stay reachable with network on (the Landlock scope is not "
                       "used: %s)", problem)
        _set_status(STATE_FAILED, version, problem)
        return None
    _set_status(STATE_ON, version, f"Landlock ABI {version}")
    return str(path)


def helper(bwrap: str | None) -> str | None:
    """The tested scope program for this bubblewrap, or None (no scope here: today's behaviour)."""
    if not bwrap or not sys.platform.startswith("linux"):
        return None
    with _lock:
        known = _ready.get(bwrap, "")
        if known == "" or (known is not None and not Path(known).is_file()):     # new, or gone (another data folder)
            try:
                _ready[bwrap] = _prepare(bwrap)
            except OSError as exc:                     # the data folder cannot be written: no scope
                logger.warning("Sandbox: the Landlock scope is not used (%s)", exc)
                _set_status(STATE_FAILED, abi(), str(exc)[:160])
                _ready[bwrap] = None
        return _ready[bwrap]


def forget() -> None:
    """Tests: prepare again at the next use."""
    with _lock:
        _ready.clear()
        _status.clear()


__all__ = ["NAME", "SCOPE_ABI", "abi", "forget", "helper", "program", "status"]
