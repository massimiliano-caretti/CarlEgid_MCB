"""
SBX-IPC: no sandbox reaches the host's IPC. The escape battery (scripts/eval/sandbox_real_tasks.py) found
/run/docker.sock connectable from inside the task sandbox (a read-only bind does not stop a connect(), and a Unix
socket crosses the network namespace): a container with the host's root mounted is a full escape. Now:

  - the task and workspace profiles cover the host's /run (and /var/run) with an empty tmpfs BEFORE every bind; a run
    with network gets back only the file /etc/resolv.conf points to, read-only, never the resolver's sockets;
  - the variables that point at host IPC (XDG_RUNTIME_DIR, the bus addresses, SSH_AUTH_SOCK, DOCKER_HOST, DISPLAY...)
    are unset inside, also when they are not set here (a caller's extra variables) and also for a sandboxed MCP
    connector whose own environment carries them; outside bubblewrap they stay (systemd-run --user needs them);
  - an approved folder under /run (other than an external disk's) is never bound, by bubblewrap or by a container;
    a project's sandbox.yaml can never mount /run, /proc, /sys or /dev into its session container;
  - the other bubblewrap builders (headless browser, answer checks, skill graders, the remote workspace) hide /run;
  - the self-test checks, from inside, that the host's sockets are not there;
  - the real sandbox: a socket listening in this user's runtime folder is not reachable, network on or off.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.sandbox.core import container, mounts, self_test


def _after(argv: list[str], option: str) -> list[str]:
    return [argv[i + 1] for i, word in enumerate(argv[:-1]) if word == option]


def _task(tmp_path, network=False, **kwargs):
    workspace = tmp_path / "ws"
    workspace.mkdir(exist_ok=True)
    return mounts._task_arguments("bwrap", workspace, kwargs.pop("writable", []), kwargs.pop("readable", []),
                                  kwargs.pop("cwd", workspace), network=network, gpu=kwargs.pop("gpu", False), **kwargs)


@pytest.mark.parametrize("network", [False, True])
def test_the_task_profile_hides_the_host_run_before_every_bind(tmp_path, network):
    if not Path("/run").is_dir():
        pytest.skip("no /run on this computer")
    argv = _task(tmp_path, network=network)
    at = argv.index("/run") - 1
    assert argv[at] == "--tmpfs"
    first_bind = min(i for i, word in enumerate(argv) if word in ("--bind", "--ro-bind") and argv[i + 1] != "/")
    assert at < first_bind                                   # later binds may only add back, never be covered
    assert f"/run/user/{os.getuid()}" not in argv            # the old partial mask is gone: /run is whole
    assert not {"/run", "/var/run"} & set(_after(argv, "--ro-bind") + _after(argv, "--bind"))


def test_with_network_only_the_resolver_file_comes_back(tmp_path, monkeypatch):
    run, etc = tmp_path / "run", tmp_path / "etc"
    (run / "systemd" / "resolve").mkdir(parents=True)
    etc.mkdir()
    stub = run / "systemd" / "resolve" / "stub-resolv.conf"
    stub.write_text("nameserver 127.0.0.53\n")
    (etc / "resolv.conf").symlink_to(stub)
    (etc / "plain.conf").write_text("nameserver 192.0.2.1\n")
    monkeypatch.setattr(mounts, "RUN_FOLDERS", (str(run),))
    assert mounts.resolver_config_binds(str(etc / "resolv.conf")) == ["--ro-bind", str(stub), str(stub)]
    assert mounts.resolver_config_binds(str(etc / "plain.conf")) == []          # a plain file in /etc: nothing to add
    assert mounts.host_ipc_masks(False) == ["--tmpfs", str(run)]
    stub.unlink()
    assert mounts.resolver_config_binds(str(etc / "resolv.conf")) == []         # dangling: nothing bound


def test_the_host_ipc_variables_are_unset_inside_even_when_not_set_here(tmp_path, monkeypatch):
    for name in ("DOCKER_HOST", "CONTAINER_HOST", "DISPLAY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/run/user/4242")
    monkeypatch.setenv("SOME_AGENT_SOCK", "/run/x.sock")
    monkeypatch.setenv("MY_SERVICE_API_KEY", "k")
    argv = _task(tmp_path)
    unset = set(_after(argv, "--unsetenv"))
    assert {"XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS", "SSH_AUTH_SOCK", "DOCKER_HOST", "CONTAINER_HOST", "DISPLAY",
            "WAYLAND_DISPLAY", "XAUTHORITY", "GPG_AGENT_INFO", "SOME_AGENT_SOCK", "MY_SERVICE_API_KEY"} <= unset
    assert "PATH" not in unset and "HOME" not in unset and "LANG" not in unset
    # the compatibility profile keeps its secrets as before, never the host IPC
    workspace = mounts.unset_arguments(secrets=False)
    assert "XDG_RUNTIME_DIR" in workspace and "MY_SERVICE_API_KEY" not in workspace


def test_an_approved_folder_under_run_is_never_bound(tmp_path, monkeypatch):
    run = tmp_path / "run"
    for folder in ("user/1000", "media/me/usb/project", "dbus"):
        (run / folder).mkdir(parents=True)
    monkeypatch.setattr(mounts, "RUN_FOLDERS", (str(run),))
    monkeypatch.setattr(mounts, "RUN_BINDABLE", (str(run / "media"),))
    other = tmp_path / "docs"
    other.mkdir()
    usb = run / "media/me/usb/project"
    kept = mounts.ipc_free([run / "user" / "1000", run, run / "dbus", run / "media", usb, other])
    assert kept == [run / "media/me/usb/project", other]
    argv = _task(tmp_path, readable=[run / "user" / "1000", other], writable=[run / "dbus"], cwd=run / "user" / "1000")
    bound = _after(argv, "--ro-bind") + _after(argv, "--bind")
    assert str(run / "user" / "1000") not in bound and str(run / "dbus") not in bound and str(other) in bound


def test_a_container_mounts_no_host_socket_and_passes_no_ipc_variable(tmp_path, monkeypatch):
    run = tmp_path / "run"
    (run / "user").mkdir(parents=True)
    monkeypatch.setattr(mounts, "RUN_FOLDERS", (str(run),))
    workspace, docs = tmp_path / "ws", tmp_path / "docs"
    workspace.mkdir()
    docs.mkdir()
    argv = container.container_arguments("/usr/bin/podman", "img", workspace, [run / "user"], [docs, run], workspace,
                                         network=False, gpu=False)
    volumes = _after(argv, "-v")
    assert not any(v.startswith(str(run)) for v in volumes) and f"{docs}:{docs}:ro" in volumes
    wrapped = container.with_run(argv, "/usr/bin/podman", "r1", {"DOCKER_HOST": "unix:///run/docker.sock",
                                                                 "XDG_RUNTIME_DIR": "/run/user/1", "OK_VALUE": "1"})
    assert "OK_VALUE=1" in wrapped and not any("DOCKER_HOST" in w or "XDG_RUNTIME_DIR" in w for w in wrapped)


@pytest.mark.parametrize("path", ["/run", "/run/user", "/var/run", "/proc", "/proc/1", "/sys", "/dev"])
def test_a_session_container_never_mounts_the_host_sockets_or_kernel_views(tmp_path, path):
    from engine.sandbox.session.declared import mount_problem

    real = Path(os.path.realpath(path))
    if not real.exists():
        pytest.skip(f"no {path} here")
    assert "never mounted" in mount_problem(real, tmp_path, [])
    assert mount_problem(Path("/usr/share"), tmp_path, []) == ""                 # an ordinary system folder still can


def test_a_sandboxed_mcp_connector_never_keeps_a_host_ipc_variable(tmp_path, monkeypatch):
    from engine.integrations import mcp_sandbox

    def fake_prefix(mode, workspace, **kwargs):
        return ["bwrap", "--unsetenv", "GITHUB_TOKEN", "--unsetenv", "XDG_RUNTIME_DIR", "--unsetenv", "DISPLAY",
                "--chdir", str(workspace)]

    monkeypatch.setattr(mounts, "sandbox_prefix", fake_prefix)
    _command, args = mcp_sandbox.wrap({"sandbox": True, "cwd": str(tmp_path)}, "node", ["s.js"],
                                      {"GITHUB_TOKEN": "t", "XDG_RUNTIME_DIR": "/run/user/1", "DISPLAY": ":0"})
    assert "GITHUB_TOKEN" not in args                                          # its own key: kept for it
    assert "XDG_RUNTIME_DIR" in args and "DISPLAY" in args                     # host IPC: unset all the same


def test_the_other_bubblewrap_builders_hide_run_too(tmp_path, monkeypatch):
    from engine.coding.remote import isolation
    from engine.core import answer_checks
    from engine.memory.skill_evals import graders
    from engine.tools.web import headless_browser

    monkeypatch.setattr("shutil.which", lambda name, *a, **k: "/usr/bin/bwrap")
    command = answer_checks.sandbox_command()
    assert command[command.index("/run") - 1] == "--tmpfs"
    script = tmp_path / "check.py"
    script.write_text("print(1)\n")
    command = graders.sandbox_command(script, tmp_path)
    assert command[command.index("/run") - 1] == "--tmpfs"
    monkeypatch.setattr(headless_browser, "_bwrap_wanted", lambda settings: True)
    command = headless_browser.browser_command("/usr/bin/chromium", ["--headless=new"], [tmp_path])
    if Path("/run").is_dir():
        assert command[command.index("/run") - 1] == "--tmpfs" and "/run/user" not in command
    assert "XDG_RUNTIME_DIR" in _after(command, "--unsetenv")
    offline, online = isolation._bwrap(False), isolation._bwrap(True)
    assert "--tmpfs /run" in offline and "/run/user" not in offline and "resolv.conf" not in offline
    assert "--tmpfs /run" in online and "resolv.conf" in online and "--unsetenv XDG_RUNTIME_DIR" in online


def test_the_self_test_fails_when_a_host_socket_is_seen():
    base = ("@@net\n    lo: 0 0\n@@seccomp\nSeccomp:\t2\n@@home\n@@resolver /run/dbus\n"
            "@@socket /run/docker.sock\n{seen}@@socket /run/user/1000/bus\n@@end\n")
    checks = self_test.judge(base.format(seen=""), set(), True) | {"abstract": {"state": "pass", "detail": ""}}
    assert checks["ipc"] == {"state": "pass", "detail": "2 hidden"} and self_test.overall(checks) == self_test.WORKING
    checks = self_test.judge(base.format(seen="visible\n"), set(), True)
    assert checks["ipc"]["state"] == "fail" and "/run/docker.sock" in checks["ipc"]["detail"]
    assert self_test.overall(checks) == self_test.DEGRADED
    assert self_test.judge(base.replace("@@end\n", ""), set(), True)["ipc"]["state"] == "unknown"


def _listening(folder: Path) -> tuple[socket.socket, Path]:
    path = folder / "carlegid-sbx-ipc-test.sock"
    server = socket.socket(socket.AF_UNIX)
    server.bind(str(path))
    server.listen(1)
    return server, path


# Connect only (nothing is ever sent): one line per socket, then the host-IPC variables the run sees
CLIENT = """import os, socket, sys
for path in sys.argv[1:]:
    s = socket.socket(socket.AF_UNIX); s.settimeout(1.0)
    try:
        s.connect(path); print("reachable")
    except OSError:
        print("hidden")
    finally:
        s.close()
print("env:" + ",".join(n for n in ("XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS", "DOCKER_HOST") if n in os.environ))
"""
# The host's own sockets of the finding (the docker group, the system bus), when this computer has them
SYSTEM_SOCKETS = ("/run/docker.sock", "/run/dbus/system_bus_socket", "/run/podman/podman.sock")


@pytest.mark.parametrize("network", [False, True])
def test_the_real_sandbox_reaches_no_socket_of_the_runtime_folder(isolated_settings, tmp_path, monkeypatch, network):
    """Through the very prefix of a tool call, when bubblewrap works here and this user has a runtime folder."""
    from engine.sandbox.core.detection import bwrap_works

    runtime = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
    if not bwrap_works() or not runtime.is_dir() or not os.access(runtime, os.W_OK):
        pytest.skip("bubblewrap or a runtime folder under /run is missing here")
    folder = Path(tempfile.mkdtemp(prefix="carlegid-ipc-", dir=runtime))
    server, path = _listening(folder)
    try:
        monkeypatch.setenv("DOCKER_HOST", f"unix://{path}")
        workspace = tmp_path / "ws"
        workspace.mkdir()
        prefix = mounts.sandbox_prefix("task", workspace, cwd=workspace, network=network, readable=[Path(sys.prefix)])
        assert prefix
        # the same client on the host reaches them (the test is not vacuous); inside, none
        host = subprocess.run([sys.executable, "-I", "-c", CLIENT, str(path), *SYSTEM_SOCKETS], capture_output=True,
                              text=True, timeout=30).stdout.splitlines()
        targets = [str(path)] + [s for s, seen in zip(SYSTEM_SOCKETS, host[1:]) if seen == "reachable"]
        assert host[0] == "reachable"
        done = subprocess.run([*prefix, sys.executable, "-I", "-c", CLIENT, *targets], capture_output=True, text=True,
                              timeout=30)
        assert done.stdout.splitlines() == ["hidden"] * len(targets) + ["env:"], done.stderr
    finally:
        server.close()
        path.unlink(missing_ok=True)
        folder.rmdir()


def test_the_compatibility_profile_hides_run_too(tmp_path, monkeypatch):
    if not Path("/run").is_dir():
        pytest.skip("no /run on this computer")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))          # its library caches are created: never the real ones
    agent = SimpleNamespace(sandbox_seccomp=False)
    argv = mounts.sandbox_prefix("workspace", tmp_path / "ws", network=False, agent=agent)
    if not argv:
        pytest.skip("bubblewrap is missing here")
    assert argv[argv.index("/run") - 1] == "--tmpfs" and "XDG_RUNTIME_DIR" in _after(argv, "--unsetenv")
