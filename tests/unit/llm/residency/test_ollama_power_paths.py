"""
L5.3c: the remaining paths of the Ollama ON / OFF switch (engine/llm/residency/ollama_power.py), everything faked:
no Ollama is stopped, started or unloaded and the GPU is never touched (fake client, fake psutil, fake commands,
fake Popen). Covered: the management detection per OS (processes, snap / systemctl probes), stopping a server
CarlEgid started, the systemd / macOS / Windows / not-owned stops, starting by snap / systemd / macOS app /
`ollama serve` / not installed, ON when the server does not come up or no loader exists or the load fails, OFF
with an unload error and the residency invalidated, the status when listing fails, the command wrapper.
"""

from __future__ import annotations

import asyncio
import subprocess
import sys
from types import SimpleNamespace

import pytest

from engine.llm.residency import ollama_power
from engine.llm.residency.ollama_power import OllamaPower


class FakeOllama:
    def __init__(self, up=True, loaded=None):
        self.up = up
        self.loaded = list(loaded or [])
        self.fail_list = False
        self.fail_unload = False

    async def is_available(self):
        return self.up

    async def loaded_models(self, max_age=0):
        if self.fail_list:
            raise RuntimeError("connection reset")
        return list(self.loaded)

    async def unload_model(self, name):
        if self.fail_unload:
            raise RuntimeError("busy")
        self.loaded = [m for m in self.loaded if (m.get("name") or m.get("model")) != name]


def _services(**kwargs):
    return SimpleNamespace(ollama=FakeOllama(**kwargs), residency=None, settings=SimpleNamespace())


class Proc:
    def __init__(self, cmdline, username="me", exe="/usr/bin/ollama", name="ollama"):
        self.info = {"name": name, "cmdline": cmdline, "username": username, "exe": exe}
        self.terminated = False
        self.owner = username

    def username(self):
        if self.owner is None:
            raise PermissionError("access denied")
        return self.owner

    def terminate(self):
        self.terminated = True


@pytest.fixture
def system(monkeypatch):
    """Sets the OS, the processes psutil lists, the programs on the PATH and the result of every command."""
    state = SimpleNamespace(processes=[], which={}, commands=[], results={})

    def set_os(name):
        monkeypatch.setattr(ollama_power.platform, "system", lambda: name)

    def fake_run(args, timeout=20.0):
        state.commands.append(args)
        return state.results.get(tuple(args), (False, "not allowed"))

    monkeypatch.setitem(sys.modules, "psutil", SimpleNamespace(process_iter=lambda attrs=None: list(state.processes)))
    monkeypatch.setattr(ollama_power.shutil, "which", lambda name: state.which.get(name))
    monkeypatch.setattr(ollama_power, "_run", fake_run)
    monkeypatch.setattr(ollama_power, "_user", lambda: "me")
    state.set_os = set_os
    set_os("Linux")
    return state


# --------------------------------------------------------------------------- #
# Management
# --------------------------------------------------------------------------- #

def test_management_per_os_and_process(system):
    system.set_os("Darwin")
    assert ollama_power.management() == "none"
    system.processes = [Proc(["/Applications/Ollama.app/ollama", "serve"])]
    assert ollama_power.management() == "app"
    system.set_os("Windows")
    assert ollama_power.management() == "user"
    system.set_os("Linux")
    system.processes = [Proc(["/snap/ollama/105/bin/ollama", "serve"], exe="/snap/ollama/105/bin/ollama")]
    assert ollama_power.management() == "snap"
    system.processes = [Proc(["/usr/local/bin/ollama", "serve"], username="ollama")]
    assert ollama_power.management() == "systemd"
    system.processes = [Proc(["/usr/local/bin/ollama", "serve"], username="root")]
    assert ollama_power.management() == "systemd"


def test_management_without_a_running_server_probes_the_services(system):
    system.processes = [Proc(["ollama", "pull", "x"])]           # a download is not the server
    assert ollama_power.management() == "none" and system.commands == []
    system.which = {"snap": "/usr/bin/snap", "systemctl": "/usr/bin/systemctl"}
    system.results[("systemctl", "cat", "ollama")] = (True, "[Unit]")
    assert ollama_power.management() == "systemd"
    system.results[("snap", "services", "ollama")] = (True, "ollama.listener enabled active")
    assert ollama_power.management() == "snap"


def test_management_skips_unreadable_processes(system):
    class Broken:
        @property
        def info(self):
            raise ProcessLookupError("gone")

    system.processes = [Broken(), Proc(["ollama", "serve"])]
    assert ollama_power.management() == "user"


def test_ollama_processes_without_psutil(monkeypatch):
    monkeypatch.setitem(sys.modules, "psutil", None)                 # import psutil -> ImportError
    assert ollama_power._ollama_processes() == []


# --------------------------------------------------------------------------- #
# Stopping
# --------------------------------------------------------------------------- #

class Started:
    def __init__(self, hangs=False):
        self.hangs, self.terminated, self.killed = hangs, False, False

    def poll(self):
        return None

    def terminate(self):
        self.terminated = True

    def wait(self, timeout):
        if self.hangs:
            raise subprocess.TimeoutExpired("ollama serve", timeout)

    def kill(self):
        self.killed = True


@pytest.mark.parametrize("hangs", [False, True])
def test_stop_a_server_carlegid_started(system, hangs):
    power = OllamaPower(SimpleNamespace())
    child = Started(hangs=hangs)
    power._started = child
    assert power._stop_server() == (True, "")
    assert child.terminated and child.killed is hangs and power._started is None


def test_stop_systemd_with_and_without_the_rule(system):
    system.processes = [Proc(["/usr/local/bin/ollama", "serve"], username="ollama")]
    power = OllamaPower(SimpleNamespace())
    stopped, note = power._stop_server()
    assert not stopped and "systemctl stop ollama" in note and "me ALL=(root) NOPASSWD" in note
    system.results[("sudo", "-n", "systemctl", "stop", "ollama")] = (True, "")
    assert power._stop_server() == (True, "")


def test_stop_snap_with_the_rule(system):
    system.processes = [Proc(["/snap/ollama/1/bin/ollama", "serve"], exe="/snap/ollama/1/bin/ollama")]
    system.results[("sudo", "-n", "snap", "stop", "ollama")] = (True, "")
    assert OllamaPower(SimpleNamespace())._stop_server() == (True, "")


def test_stop_on_macos_and_windows(system):
    system.set_os("Darwin")
    system.results[("osascript", "-e", 'quit app "Ollama"')] = (True, "")
    assert OllamaPower(SimpleNamespace())._stop_server() == (True, "")
    system.set_os("Windows")
    system.results[("taskkill", "/IM", "ollama.exe", "/F")] = (True, "")
    assert OllamaPower(SimpleNamespace())._stop_server() == (True, "")
    system.results.clear()
    assert OllamaPower(SimpleNamespace())._stop_server() == (False, "")


def test_stop_leaves_a_server_of_another_user(system, monkeypatch):
    other = Proc(["ollama", "serve"], username="someone")
    unreadable = Proc(["ollama", "serve"], username="me")
    unreadable.owner = None
    system.processes = [other, unreadable]
    monkeypatch.setattr(ollama_power, "management", lambda: "user")
    stopped, note = OllamaPower(SimpleNamespace())._stop_server()
    assert not stopped and "not owned by you" in note and not other.terminated


# --------------------------------------------------------------------------- #
# Starting
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("how,command", [("snap", ("sudo", "-n", "snap", "start", "ollama")),
                                         ("systemd", ("sudo", "-n", "systemctl", "start", "ollama"))])
def test_start_a_service(system, monkeypatch, how, command):
    monkeypatch.setattr(ollama_power, "management", lambda: how)
    power = OllamaPower(SimpleNamespace())
    started, note = power._start_server()
    assert not started and "needs your password to start" in note and "NOPASSWD" in note
    system.results[command] = (True, "")
    assert power._start_server() == (True, "")


def test_start_the_macos_app_or_ollama_serve(system, monkeypatch):
    monkeypatch.setattr(ollama_power, "management", lambda: "none")
    system.set_os("Darwin")
    system.results[("open", "-a", "Ollama")] = (True, "")
    assert OllamaPower(SimpleNamespace())._start_server() == (True, "")
    system.set_os("Linux")
    started, note = OllamaPower(SimpleNamespace())._start_server()
    assert not started and "not installed" in note
    spawned = []
    monkeypatch.setattr(ollama_power.subprocess, "Popen", lambda args, **kwargs: spawned.append((args, kwargs)) or
                        "child")
    system.which = {"ollama": "/usr/local/bin/ollama"}
    power = OllamaPower(SimpleNamespace())
    assert power._start_server() == (True, "") and power._started == "child"
    args, kwargs = spawned[0]
    assert args == ["/usr/local/bin/ollama", "serve"] and kwargs.get("start_new_session") is True
    monkeypatch.setattr(ollama_power.os, "name", "nt")
    power._start_server()
    assert "creationflags" in spawned[1][1]


# --------------------------------------------------------------------------- #
# The switch
# --------------------------------------------------------------------------- #

def test_on_when_the_server_does_not_come_up(monkeypatch):
    services = _services(up=False)
    power = OllamaPower(services)
    monkeypatch.setattr(ollama_power, "management", lambda: "none")
    monkeypatch.setattr(power, "_start_server", lambda: (True, ""))
    monkeypatch.setattr(ollama_power, "START_WAIT_S", 0.05)

    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr(ollama_power.asyncio, "sleep", no_sleep)
    answer = asyncio.run(power.on())
    assert answer["loaded_model"] == "" and answer["note"] == "Ollama did not start" and not answer["running"]
    monkeypatch.setattr(power, "_start_server", lambda: (False, "the `ollama` program is not installed"))
    assert "not installed" in asyncio.run(power.on())["note"]


def test_on_starts_then_loads_or_reports(monkeypatch):
    services = _services(up=False)
    power = OllamaPower(services)
    monkeypatch.setattr(ollama_power, "management", lambda: "user")

    def start():
        services.ollama.up = True
        return True, ""

    monkeypatch.setattr(power, "_start_server", start)
    monkeypatch.setattr(ollama_power, "WARM_UP", None)
    answer = asyncio.run(power.on())
    assert answer["running"] and answer["note"] == "no model loader in this engine"

    async def failing(services, name, evict=False):
        raise RuntimeError("out of memory")

    monkeypatch.setattr(ollama_power, "WARM_UP", (lambda services: "qwen3.5:9b", failing))
    failed = asyncio.run(power.on())
    assert failed["loaded_model"] == "" and failed["note"] == "model qwen3.5:9b not loaded: out of memory"


def test_off_with_an_unload_error_invalidates_the_residency(monkeypatch):
    services = _services(loaded=[{"model": "gemma4:12b"}])
    services.ollama.fail_unload = True
    invalidated = []
    services.residency = SimpleNamespace(invalidate=lambda: invalidated.append(True))
    monkeypatch.setattr(ollama_power, "management", lambda: "none")
    monkeypatch.setattr(ollama_power, "UNLOAD_WAIT_S", 0.0)
    power = OllamaPower(services)
    monkeypatch.setattr(power, "_stop_server", lambda: (False, "not stopped"))
    answer = asyncio.run(power.off())
    # the model stays listed after the wait: the answer says so honestly (on: still loaded)
    assert answer["unloaded"] == ["gemma4:12b"] and answer["loaded"] == ["gemma4:12b"] and answer["on"]
    assert invalidated == [True] and answer["note"] == "not stopped"


def test_off_and_status_when_listing_fails(monkeypatch):
    services = _services(loaded=[{"name": "a"}])
    power = OllamaPower(services)
    monkeypatch.setattr(ollama_power, "management", lambda: "none")
    monkeypatch.setattr(ollama_power, "UNLOAD_WAIT_S", 0.0)
    assert asyncio.run(power._wait_unloaded()) == ["a"]                # still listed when the wait is over
    services.ollama.fail_list = True
    assert asyncio.run(power._wait_unloaded()) == []
    state = asyncio.run(power.status())
    assert state["running"] and state["loaded"] == [] and state["on"] is False


def test_off_with_the_server_down_only_stops(monkeypatch):
    services = _services(up=False)
    power = OllamaPower(services)
    monkeypatch.setattr(ollama_power, "management", lambda: "none")
    monkeypatch.setattr(power, "_stop_server", lambda: (False, "nothing to stop"))
    answer = asyncio.run(power.off())
    assert answer["unloaded"] == [] and not answer["running"] and answer["note"] == "nothing to stop"


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def test_run_wrapper_on_a_local_python_and_a_missing_program(tmp_path):
    ok, out = ollama_power._run([sys.executable, "-c", "import sys; sys.stderr.write('warn'); sys.exit(0)"])
    assert ok and out == "warn"
    failed, out = ollama_power._run([sys.executable, "-c", "print('x' * 400); raise SystemExit(2)"])
    assert not failed and out == "x" * 300
    missing, out = ollama_power._run([str(tmp_path / "no-such-program")])
    assert not missing and "no-such-program" in out


def test_user_falls_back_to_the_environment(monkeypatch):
    def no_login():
        raise OSError("no controlling terminal")

    monkeypatch.setattr(ollama_power.os, "getlogin", no_login)
    monkeypatch.setenv("USER", "alice")
    assert ollama_power._user() == "alice"
    monkeypatch.delenv("USER")
    monkeypatch.delenv("USERNAME", raising=False)
    assert ollama_power._user() == "your-user"


def test_a_process_listing_that_fails_mid_read_is_tried_again_never_raised(monkeypatch):
    """psutil.process_iter can raise EBADF while it reads /proc (a descriptor closed by another thread): the power
    page got a 500; now the listing is tried once more, then nothing is seen."""
    import psutil

    from engine.llm.residency import ollama_power

    calls = []

    def failing(attrs):
        calls.append(attrs)
        raise OSError(9, "Bad file descriptor")

    monkeypatch.setattr(psutil, "process_iter", failing)
    assert ollama_power._ollama_processes() == [] and len(calls) == 2
