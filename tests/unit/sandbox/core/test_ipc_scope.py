"""
SBX-IPC-2: no sandboxed program reaches the host's abstract Unix sockets, network on too. An abstract socket has no
file to hide (it lives in the network namespace a run with network shares with the host: Xwayland's
@/tmp/.X11-unix/X0 answered the escape battery's network-on pass). engine/sandbox/core/ipc_scope.py runs bubblewrap
under Landlock's LANDLOCK_SCOPE_ABSTRACT_UNIX_SOCKET (ABI 6) through a tiny static program of our own:

  - the program's bytes match their listing (re-assembled when an assembler is installed), its ELF header is sane;
  - it runs its arguments, stops with 127 without one, and refuses to run anything when the scope cannot be applied;
  - the real sandbox with network (task profile, filter on and off, the headless browser's bubblewrap and the remote
    workspace's bubblewrap run here) cannot connect to an abstract socket of the host, while the run's own abstract
    sockets still work: this fails on the code before SBX-IPC-2;
  - on a kernel without the scope, a processor without our code, or a failed test: no scope (today's behaviour), said
    by status() and by the self-test's "abstract" check (off: degraded);
  - the remote firejail command line: the host's /run blacklisted entry by entry (the resolver file kept with
    network), the host-IPC variables removed, the scope's program with network (generated and run through sh here;
    firejail itself is not installed on this computer, so it never ran live);
  - the answer checks and skill graders unshare the network namespace (--unshare-all): no host abstract socket there.
"""

from __future__ import annotations

import os
import platform
import shutil
import socket
import struct
import subprocess
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.sandbox.core import ipc_scope, mounts, seccomp, self_test

LINUX = sys.platform.startswith("linux")
SCOPE_HERE = LINUX and ipc_scope.abi() >= ipc_scope.SCOPE_ABI and platform.machine() in ipc_scope.CODE


def _listening() -> tuple[socket.socket, str]:
    name = f"carlegid-scope-test-{uuid.uuid4().hex}"
    server = socket.socket(socket.AF_UNIX)
    server.bind("\0" + name)
    server.listen(4)
    return server, name


# The run's own abstract socket must keep working under the scope (made and reached inside the same domain)
INSIDE = """import socket, sys
own = socket.socket(socket.AF_UNIX); own.bind("\\0carlegid-own-" + sys.argv[1]); own.listen(1)
peer = socket.socket(socket.AF_UNIX); peer.connect("\\0carlegid-own-" + sys.argv[1]); print("own ok")
"""


def _connect(command: list[str], name: str) -> str:
    done = subprocess.run([*command, "-I", "-S", "-c", ipc_scope.PROBE, name], capture_output=True, text=True,
                          timeout=60, stdin=subprocess.DEVNULL)
    return done.stdout.strip() or f"exit {done.returncode}: {done.stderr[-400:]}"


# --------------------------------------------------------------------------- #
# The program
# --------------------------------------------------------------------------- #

X86_64 = """.intel_syntax noprefix
.text
_start:
    mov rbx, rsp
    mov eax, 157
    mov edi, 38
    mov esi, 1
    xor edx, edx
    xor r10d, r10d
    xor r8d, r8d
    syscall
    test rax, rax
    jnz refuse
    lea rdi, [rip + attr]
    mov esi, 24
    xor edx, edx
    mov eax, 444
    syscall
    test rax, rax
    js refuse
    mov r12, rax
    mov rdi, rax
    xor esi, esi
    mov eax, 446
    syscall
    test rax, rax
    jnz refuse
    mov rdi, r12
    mov eax, 3
    syscall
    mov rcx, [rbx]
    cmp rcx, 2
    jl noexec
    lea rsi, [rbx + 16]
    mov rdi, [rsi]
    lea rdx, [rbx + rcx*8 + 16]
    mov eax, 59
    syscall
noexec:
    lea rsi, [rip + msg_exec]
    mov edx, 46
    mov r13d, 127
    jmp report
refuse:
    lea rsi, [rip + msg_scope]
    mov edx, 53
    mov r13d, 126
report:
    mov edi, 2
    mov eax, 1
    syscall
    mov edi, r13d
    mov eax, 231
    syscall
attr:
    .quad 0, 0, 1
msg_scope:
    .ascii "bwrap-scope: the Landlock scope could not be applied\\n"
msg_exec:
    .ascii "bwrap-scope: the program could not be started\\n"
"""


@pytest.mark.skipif(not (shutil.which("as") and shutil.which("objcopy") and platform.machine() == "x86_64"),
                    reason="GNU as for x86_64 is not installed here")
def test_the_x86_64_bytes_are_their_listing(tmp_path):
    (tmp_path / "scope.s").write_text(X86_64, encoding="utf-8")
    subprocess.run(["as", "--64", "-o", str(tmp_path / "scope.o"), str(tmp_path / "scope.s")], check=True)
    subprocess.run(["objcopy", "-O", "binary", "-j", ".text", str(tmp_path / "scope.o"), str(tmp_path / "scope.bin")],
                   check=True)
    assert (tmp_path / "scope.bin").read_bytes() == ipc_scope.CODE["x86_64"] + ipc_scope.ATTR + ipc_scope.MESSAGES


@pytest.mark.parametrize("arch, machine", [("x86_64", 62), ("aarch64", 183)])
def test_the_program_is_one_loadable_segment_with_the_scope_attribute(arch, machine):
    data = ipc_scope.program(arch)
    assert data[:4] == b"\x7fELF" and data[4:6] == b"\x02\x01"                     # 64-bit, little endian
    e_type, e_machine, _version, entry, phoff = struct.unpack_from("<HHIQQ", data, 16)
    assert (e_type, e_machine, phoff) == (2, machine, 64) and entry == ipc_scope.BASE + ipc_scope.HEADERS
    kind, flags, offset, vaddr, _paddr, filesz, memsz, _align = struct.unpack_from("<IIQQQQQQ", data, 64)
    assert (kind, flags, offset, vaddr) == (1, 5, 0, ipc_scope.BASE) and filesz == memsz == len(data)
    assert ipc_scope.ATTR == struct.pack("<QQQ", 0, 0, 1)        # no file or network access handled: scope only
    assert ipc_scope.program("riscv64") is None


@pytest.mark.skipif(not SCOPE_HERE, reason="no Landlock scope (ABI 6) or no program for this processor here")
def test_the_program_runs_its_arguments_under_the_scope(tmp_path):
    path = tmp_path / ipc_scope.NAME
    path.write_bytes(ipc_scope.program())
    path.chmod(0o700)
    assert subprocess.run([str(path), "/bin/echo", "a b"], capture_output=True, text=True).stdout == "a b\n"
    for missing in ([str(path)], [str(path), str(tmp_path / "nothing")]):
        done = subprocess.run(missing, capture_output=True, text=True)
        assert done.returncode == 127 and "could not be started" in done.stderr
    server, name = _listening()
    try:
        assert _connect([sys.executable], name) == "connected"                    # the test is not vacuous
        assert _connect([str(path), sys.executable], name) == "refused 1"         # EPERM: Landlock
    finally:
        server.close()


# --------------------------------------------------------------------------- #
# The real sandboxes with network
# --------------------------------------------------------------------------- #

def _bwrap_ready() -> bool:
    from engine.sandbox.core.detection import bwrap_works

    return LINUX and bwrap_works()


@pytest.mark.skipif(not SCOPE_HERE, reason="no Landlock scope (ABI 6) or no program for this processor here")
@pytest.mark.parametrize("filtered", [True, False])
def test_a_sandboxed_run_with_network_reaches_no_host_abstract_socket(isolated_settings, tmp_path, filtered):
    """The very prefix of a tool call with network: fails on the code before SBX-IPC-2 (the connect succeeded)."""
    if not _bwrap_ready():
        pytest.skip("bubblewrap does not work here")
    seccomp.forget()
    workspace = tmp_path / "ws"
    workspace.mkdir()
    prefix = mounts.sandbox_prefix("task", workspace, network=True, agent=SimpleNamespace(sandbox_seccomp=filtered))
    assert Path(prefix[0]).name == ("bwrap-seccomp.sh" if filtered else "bwrap-scoped.sh")
    server, name = _listening()
    try:
        assert _connect([sys.executable], name) == "connected"
        assert _connect([*prefix, sys.executable], name) == "refused 1"
        own = subprocess.run([*prefix, sys.executable, "-I", "-S", "-c", INSIDE, uuid.uuid4().hex],
                             capture_output=True, text=True, timeout=60)
        assert own.stdout.strip() == "own ok", own.stderr[-400:]
        assert ipc_scope.status()["state"] == ipc_scope.STATE_ON
    finally:
        server.close()
        seccomp.forget()


@pytest.mark.skipif(not SCOPE_HERE or not os.access("/usr/bin/python3", os.X_OK),
                    reason="no Landlock scope here, or no /usr/bin/python3 (HOME is hidden in the browser's sandbox)")
def test_the_headless_browsers_bubblewrap_is_scoped_too(isolated_settings, tmp_path, monkeypatch):
    from engine.tools.web import headless_browser

    if not _bwrap_ready():
        pytest.skip("bubblewrap does not work here")
    seccomp.forget()
    monkeypatch.setattr(headless_browser, "_bwrap_wanted", lambda settings=None: True)
    command = headless_browser.browser_command("/usr/bin/python3", [], [tmp_path])
    prefix = command[:command.index("/usr/bin/python3")]
    assert Path(prefix[0]).name == "bwrap-scoped.sh" and "--seccomp" not in Path(prefix[0]).read_text()
    server, name = _listening()
    try:
        assert _connect(["/usr/bin/python3"], name) == "connected"
        assert _connect([*prefix, "/usr/bin/python3"], name) == "refused 1"
    finally:
        server.close()
        seccomp.forget()


@pytest.mark.skipif(not SCOPE_HERE or not os.access("/usr/bin/python3", os.X_OK),
                    reason="no Landlock scope here, or no /usr/bin/python3")
def test_the_remote_workspaces_bubblewrap_with_network_is_scoped(tmp_path):
    """The remote shell lines, run on this computer (the remote host could be this one)."""
    from engine.coding.remote import isolation

    if not _bwrap_ready():
        pytest.skip("bubblewrap does not work here")
    lines = isolation.prefix(isolation.Choice(isolation.BWRAP), network=True)
    script = f'R={tmp_path}\np={tmp_path}\n{lines}\nexec "$@" /usr/bin/python3 -I -S -c "$PROBE" "$NAME"'
    server, name = _listening()
    try:
        done = subprocess.run(["/bin/sh", "-c", script], capture_output=True, text=True, timeout=60,
                              env={**os.environ, "PROBE": ipc_scope.PROBE, "NAME": name})
        assert done.stdout.strip() == "refused 1", done.stderr[-400:]
    finally:
        server.close()
    assert "python3" not in isolation.prefix(isolation.Choice(isolation.BWRAP), network=False)


# --------------------------------------------------------------------------- #
# Without the scope: today's behaviour, said
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("version, arch, test, state", [
    (5, "x86_64", "", ipc_scope.STATE_UNSUPPORTED),
    (0, "x86_64", "", ipc_scope.STATE_UNSUPPORTED),
    (6, "riscv64", "", ipc_scope.STATE_UNSUPPORTED),
    (8, "x86_64", "its test answered 'connected'", ipc_scope.STATE_FAILED),
])
def test_without_a_working_scope_bubblewrap_runs_as_before(isolated_settings, monkeypatch, version, arch, test, state):
    monkeypatch.setattr(ipc_scope, "abi", lambda: version)
    monkeypatch.setattr(ipc_scope.platform, "machine", lambda: arch)
    monkeypatch.setattr(ipc_scope, "_test", lambda path, bwrap: test)
    monkeypatch.setattr(seccomp, "_self_test", lambda script: "")
    seccomp.forget()
    try:
        assert ipc_scope.helper("/usr/bin/bwrap") is None and ipc_scope.status()["state"] == state
        assert seccomp.launcher("/usr/bin/bwrap", enabled=False) == "/usr/bin/bwrap"
        if arch == "x86_64":                                     # the filter's launcher: bubblewrap without the scope
            script = Path(seccomp.launcher("/usr/bin/bwrap", enabled=True))
            assert script.name == "bwrap-seccomp.sh" and ipc_scope.NAME not in script.read_text()
    finally:
        seccomp.forget()


def test_with_the_scope_both_launchers_run_bubblewrap_through_it(isolated_settings, monkeypatch):
    monkeypatch.setattr(ipc_scope, "abi", lambda: 7)
    monkeypatch.setattr(ipc_scope.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(ipc_scope, "_test", lambda path, bwrap: "")
    monkeypatch.setattr(seccomp, "_self_test", lambda script: "")
    seccomp.forget()
    try:
        filtered = Path(seccomp.launcher("/usr/bin/bwrap", enabled=True)).read_text()
        scoped = Path(seccomp.launcher("/usr/bin/bwrap", enabled=False))
        assert f"/{ipc_scope.NAME}' '/usr/bin/bwrap' --seccomp 3 \"$@\"" in filtered
        assert scoped.name == "bwrap-scoped.sh" and scoped.read_text().endswith(
            f"/{ipc_scope.NAME}' '/usr/bin/bwrap' \"$@\"\n")
        helper = Path(ipc_scope.helper("/usr/bin/bwrap"))
        assert helper.read_bytes() == ipc_scope.program("x86_64") and helper.stat().st_mode & 0o777 == 0o700
        assert ipc_scope.status() == {"state": "on", "abi": 7, "detail": "Landlock ABI 7"}
    finally:
        seccomp.forget()


@pytest.mark.parametrize("output, scope, state", [
    ("refused 1\n", {"state": "on", "detail": "Landlock ABI 8"}, "pass"),
    ("refused 111\n", {"state": "unsupported", "detail": "Landlock ABI 5"}, "pass"),
    ("connected\n", {"state": "unsupported", "detail": "Landlock ABI 5"}, "off"),
    ("connected\n", {"state": "failed", "detail": "its test answered 'x'"}, "fail"),
    ("connected\n", {"state": "on", "detail": "Landlock ABI 8"}, "fail"),
    ("", {"state": "on"}, "unknown"),
])
def test_the_self_test_says_whether_host_abstract_sockets_stay_reachable(output, scope, state):
    check = self_test.judge_abstract(output, scope)
    assert check["state"] == state
    checks = {name: {"state": "pass"} for name in self_test.CHECKS} | {"abstract": check}
    assert self_test.overall(checks) == {"pass": self_test.WORKING, "unknown": self_test.UNKNOWN}.get(
        state, self_test.DEGRADED)


@pytest.mark.skipif(not SCOPE_HERE, reason="no Landlock scope (ABI 6) or no program for this processor here")
def test_the_real_self_test_passes_the_abstract_check(isolated_settings):
    if not _bwrap_ready():
        pytest.skip("bubblewrap does not work here")
    self_test.forget()
    seccomp.forget()
    try:
        result = self_test.run(isolated_settings.agent)
    finally:
        seccomp.forget()
    assert result["checks"]["abstract"]["state"] == "pass", result["checks"]["abstract"]
    assert result["checks"]["abstract"]["detail"].startswith("Landlock scope")


# --------------------------------------------------------------------------- #
# The remote firejail variant (generated and run through sh; firejail never ran here) and the netns-only builders
# --------------------------------------------------------------------------- #

def _words(lines: str, run: Path, home: Path) -> list[str]:
    script = f'R={run.parent / "project"}\np=$R\nHOME={home}\n{lines}\nprintf "%s\\0" "$@"'
    return subprocess.run(["/bin/sh", "-c", script], capture_output=True, text=True, timeout=30,
                          check=True).stdout.split("\0")[:-1]


@pytest.mark.parametrize("network", [False, True])
def test_the_remote_firejail_line_blacklists_the_host_run(tmp_path, network):
    from engine.coding.remote import isolation

    run = tmp_path / "run"
    for folder in ("user/1000", "systemd/resolve", "dbus", ".hidden"):
        (run / folder).mkdir(parents=True)
    for name in ("docker.sock", "systemd/resolve/stub-resolv.conf", "systemd/resolve/io.systemd.Resolve",
                 "systemd/notify", "dbus/system_bus_socket"):
        (run / name).write_text("")
    (tmp_path / "etc").mkdir()
    (tmp_path / "etc" / "resolv.conf").symlink_to(run / "systemd/resolve/stub-resolv.conf")
    lines = isolation.run_blacklist(network, runs=(str(run),), conf=str(tmp_path / "etc" / "resolv.conf"))
    found = sorted(word.split("=", 1)[1] for word in _words(lines, run, tmp_path / "home"))
    if network:                             # the resolver file stays; every sibling on its way is blacklisted
        assert found == sorted(str(run / name) for name in (
            ".hidden", "dbus", "docker.sock", "user", "systemd/notify", "systemd/resolve/io.systemd.Resolve"))
    else:
        assert found == sorted(str(run / name) for name in (".hidden", "dbus", "docker.sock", "systemd", "user"))


@pytest.mark.parametrize("network", [False, True])
def test_the_remote_firejail_command_removes_host_ipc(tmp_path, network):
    from engine.coding.remote import isolation

    lines = isolation.prefix(isolation.Choice(isolation.FIREJAIL), network=network)
    words = _words(lines, tmp_path / "run", tmp_path / "home")
    assert words[0] == "firejail" and ("--net=none" in words) != network
    assert {f"--rmenv={name}" for name in mounts.SOCKET_ENV} <= set(words)
    if Path("/run/docker.sock").exists():
        assert "--blacklist=/run/docker.sock" in words
    assert "--blacklist=/run" not in words                     # entry by entry: firejail keeps its own /run setup
    scoped = os.access("/usr/bin/python3", os.X_OK) and network
    assert (words[-5:-1] == ["/usr/bin/python3", "-I", "-S", "-c"]) == scoped
    if scoped:
        assert words[-1] == isolation.SCOPE_SNIPPET


@pytest.mark.skipif(not SCOPE_HERE or not os.access("/usr/bin/python3", os.X_OK), reason="no scope or python3 here")
def test_the_remote_scope_snippet_scopes_and_runs_the_command():
    from engine.coding.remote import isolation

    server, name = _listening()
    try:
        done = subprocess.run(["/usr/bin/python3", "-I", "-S", "-c", isolation.SCOPE_SNIPPET, "/usr/bin/python3",
                               "-I", "-S", "-c", ipc_scope.PROBE, name], capture_output=True, text=True, timeout=30)
        assert done.stdout.strip() == "refused 1", done.stderr
    finally:
        server.close()


def test_the_answer_checks_and_graders_unshare_the_network_namespace(tmp_path, monkeypatch):
    """Their runs never have network: the host's abstract sockets live in another namespace."""
    from engine.core import answer_checks
    from engine.memory.skill_evals import graders

    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/bwrap")
    script = tmp_path / "check.py"
    script.write_text("")
    for command in (answer_checks.sandbox_command(), graders.sandbox_command(script, tmp_path)):
        assert command[0] == "/usr/bin/bwrap" and "--unshare-all" in command and "--share-net" not in command
