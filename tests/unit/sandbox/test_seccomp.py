"""
SEC-3: the seccomp filter around every bubblewrap sandbox (engine/sandbox/core/seccomp.py). Pure: the compiled
program is whole instructions, checks the architecture first (another ABI: EPERM), on x86_64 the x32 numbers, then
each denied call, and allows the rest. In a real sandbox (skipped without a working bubblewrap): through the task
profile's prefix, the denied calls answer EPERM (perf_event_open, name_to_handle_at, an x32 call) where the kernel
alone answers otherwise, ordinary work still runs (a file written in the workspace, a child process); with
agent.sandbox_seccomp off the kernel's own answers come back; options appended after the prefix keep working.
"""

from __future__ import annotations

import json
import platform
import struct
import subprocess
import sys
from types import SimpleNamespace

import pytest

from engine.sandbox.core import seccomp
from engine.sandbox.core.detection import bwrap_works


def _decode(program: bytes) -> list[tuple[int, int, int, int]]:
    return [struct.unpack("<HBBI", program[i:i + 8]) for i in range(0, len(program), 8)]


def test_the_program_checks_the_abi_then_each_denied_call():
    for arch in ("x86_64", "aarch64"):
        program = seccomp.program(arch)
        assert program and len(program) % 8 == 0
        rows = _decode(program)
        assert rows[0] == (seccomp.LD_ABS, 0, 0, seccomp.ARCH) and rows[1][3] == seccomp.AUDIT_ARCH[arch]
        assert rows[2] == (seccomp.RET, 0, 0, seccomp.RET_ERRNO | seccomp.EPERM)          # another ABI
        assert rows[-2] == (seccomp.RET, 0, 0, seccomp.RET_ALLOW) and rows[-1][3] == seccomp.RET_ERRNO | seccomp.EPERM
        checks = rows[4:-2]
        for index, (code, jt, jf, value) in enumerate(checks):
            assert jf == 0 and 4 + index + 1 + jt == len(rows) - 1                         # every match: EPERM
        denied = [value for code, _, _, value in checks if code == seccomp.JEQ]
        assert denied == seccomp.numbers(arch) and len(denied) >= 35
    x86 = _decode(seccomp.program("x86_64"))
    assert x86[4] == (seccomp.JGE, len(x86) - 6, 0, seccomp.X32_BIT)                        # x32 calls refused
    assert 250 in seccomp.numbers("x86_64") and 425 in seccomp.numbers("x86_64")           # keyctl, io_uring
    assert seccomp.program("riscv64") is None


PROBE = r'''
import ctypes, json, os, subprocess, sys
libc = ctypes.CDLL(None, use_errno=True)
def call(number, *args):
    result = libc.syscall(number, *args)
    return ctypes.get_errno() if result == -1 else 0
open("written.txt", "w").write("ok")
child = subprocess.run(["/bin/echo", "child"], capture_output=True, text=True).stdout.strip()
print(json.dumps({"perf": call(298, 0, 0, -1, -1, 0), "handle": call(303, -100, 0, 0, 0, 0),
                  "x32": call(0x40000000 | 39), "child": child, "pid": os.getpid() > 0}))
'''


@pytest.mark.skipif(platform.machine() != "x86_64" or not sys.platform.startswith("linux"), reason="x86_64 Linux")
def test_denied_calls_answer_eperm_inside_a_real_sandbox(isolated_settings, tmp_path):
    if not bwrap_works():
        pytest.skip("bubblewrap cannot create namespaces here")
    seccomp.forget()
    try:
        results = _probe(tmp_path)
    finally:
        seccomp.forget()                                  # the launcher of this test's data folder stays here
    on, off = results["on"], results["off"]
    assert on["perf"] == on["handle"] == on["x32"] == 1                                    # EPERM from the filter
    assert 1 not in (off["perf"], off["handle"], off["x32"])                               # the kernel's own answers
    assert on["child"] == off["child"] == "child" and on["pid"]


def _probe(tmp_path) -> dict:
    from engine.sandbox.core.mounts import sandbox_prefix

    results = {}
    for name, enabled in (("on", True), ("off", False)):
        workspace = tmp_path / name
        workspace.mkdir()
        agent = SimpleNamespace(sandbox_seccomp=enabled)
        prefix = sandbox_prefix("task", workspace, agent=agent)
        assert prefix and (prefix[0].endswith("bwrap-seccomp.sh") == enabled)
        command = [*prefix, "--setenv", "PROBE", "1", sys.executable, "-I", "-c", PROBE]     # options after the prefix
        done = subprocess.run(command, capture_output=True, text=True, timeout=60, cwd=workspace)
        assert done.returncode == 0, done.stderr[-1500:]
        results[name] = json.loads(done.stdout.strip().splitlines()[-1])
        assert (workspace / "written.txt").read_text() == "ok"
    return results
