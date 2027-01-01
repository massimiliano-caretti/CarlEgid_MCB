"""
The server install in one command (scripts/install/server_install.sh), the container's first-start settings
(scripts/install/docker/seed_settings.py), the health check's port and the local smoke script
(scripts/ci/docker_smoke.sh).
Offline: a fake `docker` on PATH records every command line and answers `compose version`, `info` and `ps`; it fails
on anything that would build, pull or run outside compose. No image is built, nothing is started.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import socket
import stat
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

PROJECT = Path(__file__).resolve().parents[2]
DOCKER = PROJECT / "scripts" / "install" / "docker"
INSTALLER = PROJECT / "scripts" / "install" / "server_install.sh"
SMOKE = PROJECT / "scripts" / "ci" / "docker_smoke.sh"

FAKE_DOCKER = r'''#!{python}
import json, os, sys
argv = sys.argv[1:]
with open(os.environ["FAKE_DOCKER_LOG"], "a", encoding="utf-8") as log:
    log.write(json.dumps(argv) + "\n")
version = os.environ.get("FAKE_COMPOSE_VERSION", "2.30.3")
if argv[:1] == ["info"]:
    print(os.environ.get("FAKE_RUNTIMES", "io.containerd.runc.v2 runc"))
elif argv[:1] == ["compose"]:
    if "version" in argv[1:3]:
        if not version:
            sys.exit(1)
        print(version if "--short" in argv else f"Docker Compose version v{version}")
    elif "ps" in argv and "-q" in argv:
        print(os.environ.get("FAKE_RUNNING", ""))
    elif "up" in argv and os.environ.get("FAKE_UP_FAILS"):
        sys.exit(1)
else:
    sys.stderr.write("the fake docker refuses " + " ".join(argv) + "\n")
    sys.exit(99)
'''


def _module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _free_ports(count: int) -> list[int]:
    sockets = [socket.socket() for _ in range(count)]
    try:
        for sock in sockets:
            sock.bind(("127.0.0.1", 0))
        return [sock.getsockname()[1] for sock in sockets]
    finally:
        for sock in sockets:
            sock.close()


class Server:
    """The installer run against the fake docker, its env file in tmp_path."""

    def __init__(self, tmp_path: Path):
        self.bin = tmp_path / "bin"
        self.bin.mkdir()
        fake = self.bin / "docker"
        fake.write_text(FAKE_DOCKER.replace("{python}", sys.executable), encoding="utf-8")
        fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
        self.log = tmp_path / "docker.log"
        self.env_file = tmp_path / "state" / ".env"
        self.ports = _free_ports(3)
        self.environ = {**os.environ, "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
                        "FAKE_DOCKER_LOG": str(self.log), "CARLEGID_SERVER_ENV": str(self.env_file),
                        "CARLEGID_NVIDIA_SMI": "false", "CARLEGID_NVIDIA_CTK": "no-such-nvidia-ctk"}

    def gpu(self, *, toolkit: bool) -> None:
        self.environ["CARLEGID_NVIDIA_SMI"] = "true"
        if toolkit:
            self.environ["FAKE_RUNTIMES"] = "io.containerd.runc.v2 nvidia runc"

    def run(self, *args: str, ports: bool = True, **env: str) -> subprocess.CompletedProcess:
        port_args = ["--engine-port", str(self.ports[0]), "--interface-port", str(self.ports[1]),
                     "--artifacts-port", str(self.ports[2])] if ports else []
        return subprocess.run(["bash", str(INSTALLER), *port_args, *args], capture_output=True, text=True,
                              env={**self.environ, **env}, timeout=60)

    def calls(self) -> list[list[str]]:
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]

    def ups(self) -> list[list[str]]:
        return [call for call in self.calls() if call[:1] == ["compose"] and "up" in call]

    def saved(self) -> dict[str, str]:
        lines = self.env_file.read_text(encoding="utf-8").splitlines()
        return dict(line.split("=", 1) for line in lines if line and not line.startswith("#"))


@pytest.fixture
def server(tmp_path):
    return Server(tmp_path)


def _files(call: list[str]) -> list[str]:
    return [Path(call[i + 1]).name for i, part in enumerate(call) if part == "-f"]


# --------------------------------------------------------------------------- #
# The installer
# --------------------------------------------------------------------------- #

def test_dry_run_prints_the_plan_and_changes_nothing(server):
    done = server.run("--dry-run", "--ollama", "bundled")
    assert done.returncode == 0, done.stderr
    assert "dry run" in done.stdout and "would run: docker compose" in done.stdout
    assert f"CARLEGID_ENGINE_PORT={server.ports[0]}" in done.stdout and "GPU: none" in done.stdout
    assert not server.env_file.exists() and server.ups() == []
    assert all("up" not in call and "down" not in call for call in server.calls())


def test_install_on_the_cpu_with_the_bundled_ollama(server):
    done = server.run("--ollama", "bundled")
    assert done.returncode == 0, done.stderr
    [up] = server.ups()
    assert _files(up) == ["compose.yaml"]
    assert up[up.index("up"):][:6] == ["up", "-d", "--build", "--remove-orphans", "--wait", "--wait-timeout"]
    assert up[-1] == "900" and up[up.index("-p") + 1] == "carlegid"           # every service: ollama too
    assert up[up.index("--env-file") + 1] == str(server.env_file)
    saved = server.saved()
    assert saved["CARLEGID_GPU"] == "none" and saved["CARLEGID_OLLAMA"] == "bundled"
    assert saved["CARLEGID_LAN_ACCESS"] == "0"
    assert saved["CARLEGID_ENGINE_PORT"] == str(server.ports[0])
    assert "CarlEgid is running" in done.stdout and "ollama pull" in done.stdout
    assert f"http://127.0.0.1:{server.ports[1]}" in done.stdout and "owner (administrator)" in done.stdout


def test_nvidia_gpu_with_the_container_toolkit(server):
    server.gpu(toolkit=True)
    assert server.run("--ollama", "bundled").returncode == 0
    [up] = server.ups()
    assert _files(up) == ["compose.yaml", "compose.nvidia.yaml"]
    assert server.saved()["CARLEGID_GPU"] == "nvidia"


def test_nvidia_gpu_without_the_toolkit_falls_back_to_the_cpu(server):
    server.gpu(toolkit=False)
    done = server.run("--ollama", "bundled")
    assert done.returncode == 0, done.stderr
    assert "NVIDIA Container Toolkit" in done.stdout and server.saved()["CARLEGID_GPU"] == "none"
    assert _files(server.ups()[0]) == ["compose.yaml"]
    assert server.run("--gpu", "nvidia", "--ollama", "bundled").returncode == 0         # forced: the owner's call
    assert _files(server.ups()[-1]) == ["compose.yaml", "compose.nvidia.yaml"]


def test_an_ollama_of_this_computer_starts_only_engine_and_interface(server):
    done = server.run("--ollama-url", "http://192.168.1.20:11434")
    assert done.returncode == 0, done.stderr
    [up] = server.ups()
    assert _files(up) == ["compose.yaml", "compose.host-ollama.yaml"] and up[-2:] == ["engine", "interface"]
    assert server.saved()["CARLEGID_OLLAMA"] == "host"
    assert server.saved()["CARLEGID_OLLAMA_URL"] == "http://192.168.1.20:11434"


def test_running_twice_keeps_the_choices_and_the_same_command(server):
    assert server.run("--lan", "--ollama", "bundled", "--profile", "coding").returncode == 0
    first, first_text = server.saved(), server.env_file.read_text(encoding="utf-8")
    with socket.socket() as busy:                    # the stack of the first run now holds its port
        busy.bind(("127.0.0.1", server.ports[0]))
        busy.listen()
        again = server.run(ports=False, FAKE_RUNNING="0123abcd")
    assert again.returncode == 0, again.stderr
    assert server.env_file.read_text(encoding="utf-8") == first_text
    assert first["CARLEGID_LAN_ACCESS"] == "1" and first["CARLEGID_PROFILE"] == "coding"
    one, two = server.ups()
    assert one == two
    assert f"https://127.0.0.1:{server.ports[1]}" in again.stdout and "local network too" in again.stdout
    assert server.run("--no-lan", ports=False, FAKE_RUNNING="0123abcd").returncode == 0
    assert server.saved()["CARLEGID_LAN_ACCESS"] == "0"


def test_a_port_held_by_another_program_is_refused(server):
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", server.ports[1]))
        busy.listen()
        done = server.run("--ollama", "bundled")
    assert done.returncode == 2 and f"port {server.ports[1]} is taken" in done.stderr
    assert server.ups() == [] and not server.env_file.exists()


@pytest.mark.parametrize("args, message", [
    (["--engine-port", "8775"], "8770-8779"),
    (["--engine-port", "80"], "between 1024 and 65535"),
    (["--engine-port", "18780", "--interface-port", "18780"], "must differ"),
    (["--profile", "huge"], "--profile"),
    (["--gpu", "amd"], "--gpu"),
    (["--ollama-url", "file:///etc/passwd"], "--ollama-url"),
    (["--ollama-url", "http://x;touch y"], "--ollama-url"),
    (["--project", "Bad Name"], "--project"),
    (["--tag", "$(id)"], "--tag"),
    (["--wait-timeout", "soon"], "--wait-timeout"),
    (["--bogus"], "unknown option"),
])
def test_bad_choices_are_refused_before_anything_runs(server, args, message):
    done = server.run("--ollama", "bundled", *args)
    assert done.returncode == 2 and message in done.stderr
    assert server.ups() == [] and not server.env_file.exists()


def test_the_env_file_is_read_as_text_never_run(server, tmp_path):
    marker = tmp_path / "ran"
    server.env_file.parent.mkdir(parents=True)
    server.env_file.write_text(f"EVIL=$(touch {marker})\n\nCARLEGID_PROFILE=minimal\n`touch {marker}`\n",
                               encoding="utf-8")
    done = server.run("--ollama", "bundled")
    assert done.returncode == 0, done.stderr
    assert not marker.exists() and server.saved()["CARLEGID_PROFILE"] == "minimal" and "EVIL" not in server.saved()


def test_docker_compose_missing_or_too_old(server):
    missing = server.run("--ollama", "bundled", FAKE_COMPOSE_VERSION="")
    assert missing.returncode == 2 and "compose plugin" in missing.stderr
    old = server.run("--ollama", "bundled", FAKE_COMPOSE_VERSION="2.20.2")
    assert old.returncode == 2 and "too old" in old.stderr
    planned = server.run("--dry-run", "--ollama", "bundled", FAKE_COMPOSE_VERSION="")
    assert planned.returncode == 0 and "compose plugin" in planned.stdout       # the plan still shows it


def test_stop_and_status_keep_the_volumes(server):
    assert server.run("--stop").returncode == 2                                  # nothing installed yet
    assert server.run("--ollama", "bundled").returncode == 0
    assert server.run("--stop", ports=False).returncode == 0
    assert server.run("--status", ports=False).returncode == 0
    downs = [call for call in server.calls() if "down" in call]
    assert len(downs) == 1 and "-v" not in downs[0] and "--volumes" not in downs[0]
    assert any(call[-1] == "ps" for call in server.calls())


def test_a_failed_start_is_reported(server):
    assert server.run("--ollama", "bundled", FAKE_UP_FAILS="1").returncode != 0


# --------------------------------------------------------------------------- #
# The container's first-start settings and its health check
# --------------------------------------------------------------------------- #

@pytest.fixture(scope="module")
def seeder():
    return _module(DOCKER / "seed_settings.py", "docker_seed_settings")


SEED_ENV = {"CARLEGID_ENGINE_PORT": "18780", "CARLEGID_INTERFACE_PORT": "18781", "CARLEGID_ARTIFACTS_PORT": "18782",
            "CARLEGID_LAN_ACCESS": "1", "CARLEGID_OLLAMA_URL": "http://127.0.0.1:9/"}


def test_seed_writes_the_choices_then_only_what_changed(seeder, tmp_path):
    target = tmp_path / "state" / "settings.local.yaml"
    assert seeder.seed(target, SEED_ENV) == list(seeder.MANAGED)
    data = yaml.safe_load(target.read_text(encoding="utf-8"))
    assert data["server"] == {"engine_port": 18780, "interface_port": 18781, "artifacts_port": 18782,
                              "lan_access": True}
    assert data["ollama"]["base_url"] == "http://127.0.0.1:9" and data["paths"]["data_dir"] == "/var/lib/carlegid/data"
    with target.open("a", encoding="utf-8") as owner:                            # Settings, or the owner by hand
        owner.write("agent:\n  max_steps: 7   # mine\n")
    before = target.read_text(encoding="utf-8")
    assert seeder.seed(target, SEED_ENV) == [] and target.read_text(encoding="utf-8") == before   # a plain restart
    assert seeder.seed(target, {**SEED_ENV, "CARLEGID_LAN_ACCESS": "0"}) == ["server.lan_access"]  # --no-lan
    text = target.read_text(encoding="utf-8")
    assert yaml.safe_load(text)["server"]["lan_access"] is False and "max_steps: 7   # mine" in text
    assert text.startswith("# CarlEgid's local settings") and text.replace("false", "true") == before


def test_seed_takes_an_older_volume_as_it_is(seeder, tmp_path):
    target = tmp_path / "settings.local.yaml"
    target.write_text("server:\n  lan_access: true   # opened by hand\n", encoding="utf-8")   # no record yet
    assert seeder.seed(target, {}) == []
    assert target.read_text(encoding="utf-8") == "server:\n  lan_access: true   # opened by hand\n"
    assert json.loads((tmp_path / seeder.RECORD).read_text(encoding="utf-8"))["server.lan_access"] is False
    assert seeder.seed(target, {"CARLEGID_ENGINE_PORT": "18780"}) == ["server.engine_port"]   # a later choice
    assert yaml.safe_load(target.read_text(encoding="utf-8"))["server"] == {"lan_access": True, "engine_port": 18780}


def test_seed_keeps_a_file_it_cannot_edit_as_text(seeder, tmp_path, monkeypatch):
    target = tmp_path / "settings.local.yaml"
    seeder.seed(target, {})
    target.write_text("- not a mapping\n", encoding="utf-8")
    monkeypatch.setenv("CARLEGID_LAN_ACCESS", "1")
    assert seeder.main([str(target)]) == 0 and target.read_text(encoding="utf-8") == "- not a mapping\n"


def test_seed_defaults_are_this_computer_only(seeder):
    data = seeder.settings({})
    assert data["server"] == {"engine_port": 8780, "interface_port": 8781, "artifacts_port": 8782, "lan_access": False}
    assert data["ollama"]["base_url"] == "http://127.0.0.1:11434"


@pytest.mark.parametrize("env", [{"CARLEGID_ENGINE_PORT": "8771"}, {"CARLEGID_ENGINE_PORT": "abc"},
                                 {"CARLEGID_INTERFACE_PORT": "8780"}, {"CARLEGID_LAN_ACCESS": "yes"},
                                 {"CARLEGID_OLLAMA_URL": "ftp://host"}])
def test_seed_refuses_bad_values(seeder, tmp_path, monkeypatch, env):
    with pytest.raises(seeder.SeedError):
        seeder.settings(env)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    target = tmp_path / "settings.local.yaml"
    assert seeder.main([str(target)]) == 2 and not target.exists()               # the container stops, says why


def test_healthcheck_follows_the_settings_file(tmp_path, monkeypatch):
    health = _module(DOCKER / "healthcheck.py", "docker_healthcheck_ports")
    monkeypatch.delenv("CARLEGID_ENGINE_PORT", raising=False)
    monkeypatch.setenv("CARLEGID_LOCAL_CONFIG", str(tmp_path / "missing.yaml"))
    assert health.service_port("engine") == 8780 and health.service_port("interface") == 8781
    monkeypatch.setenv("CARLEGID_ENGINE_PORT", "18780")
    assert health.service_port("engine") == 18780
    settings = tmp_path / "settings.local.yaml"
    settings.write_text("server:\n  engine_port: 18790\n  interface_port: 18791\n", encoding="utf-8")
    monkeypatch.setenv("CARLEGID_LOCAL_CONFIG", str(settings))
    assert health.service_port("engine") == 18790 and health.service_port("interface") == 18791
    settings.write_text("server: [not, a, mapping\n", encoding="utf-8")
    assert health.service_port("engine") == 18780                                # unreadable: the environment's


# --------------------------------------------------------------------------- #
# The image, the compose files and the smoke script
# --------------------------------------------------------------------------- #

class ComposeLoader(yaml.SafeLoader):
    """Compose's own tags (!reset, !override) read as their value."""


ComposeLoader.add_multi_constructor("!", lambda loader, suffix, node: loader.construct_mapping(node)
                                    if isinstance(node, yaml.MappingNode) else loader.construct_object(node))


def _compose(name: str) -> dict:
    return yaml.load((DOCKER / name).read_text(encoding="utf-8"), Loader=ComposeLoader)  # noqa: S506 - safe subclass


def test_compose_passes_the_choices_to_both_services():
    services = _compose("compose.yaml")["services"]
    for name in ("engine", "interface"):
        environment = services[name]["environment"]
        assert environment["CARLEGID_ENGINE_PORT"] == "${CARLEGID_ENGINE_PORT:-8780}"
        assert environment["CARLEGID_LAN_ACCESS"] == "${CARLEGID_LAN_ACCESS:-0}"           # safe by default
        assert "carlegid-state:/var/lib/carlegid" in services[name]["volumes"]
        assert "healthcheck.py" in " ".join(services[name]["healthcheck"]["test"])
    assert "environment" in _compose("compose.nvidia.yaml")["services"]["engine"]                  # merged, not lost


def test_host_ollama_override_drops_only_the_dependency():
    text = (DOCKER / "compose.host-ollama.yaml").read_text(encoding="utf-8")
    assert "depends_on: !reset {}" in text
    assert _compose("compose.host-ollama.yaml") == {"services": {"engine": {"depends_on": {}}}}


def test_the_image_seeds_its_settings_and_keeps_data_in_the_volume():
    entrypoint = (DOCKER / "entrypoint.sh").read_text(encoding="utf-8")
    assert "seed_settings.py" in entrypoint and "settings.docker.yaml" not in entrypoint.split("set -eu", 1)[1]
    dockerfile = (DOCKER / "Dockerfile").read_text(encoding="utf-8")
    assert 'VOLUME ["/var/lib/carlegid"]' in dockerfile and "HEALTHCHECK" in dockerfile
    ignored = (DOCKER / "Dockerfile.dockerignore").read_text(encoding="utf-8").splitlines()
    assert "**/.env" in ignored                                                  # the installer's choices stay out


def test_no_install_file_uses_the_forbidden_ports():
    """Ports 8770-8779 are another program's: named only by the checks that refuse them."""
    configs = [path for path in DOCKER.iterdir() if path.is_file() and path.name not in {".env", "seed_settings.py"}]
    for path in configs:
        ports = {int(port) for port in re.findall(r"(?<![\d.])(87[0-9]{2})(?!\d)", path.read_text(encoding="utf-8"))}
        assert not ports & set(range(8770, 8780)), (path.name, ports)
    defaults = re.findall(r"\[CARLEGID_\w+_PORT\]=(\d+)", INSTALLER.read_text(encoding="utf-8"))
    assert sorted(map(int, defaults)) == [8780, 8781, 8782]
    seeder = _module(DOCKER / "seed_settings.py", "docker_seed_ports")
    assert sorted(default for _, default in seeder.PORTS.values()) == [8780, 8781, 8782]


def test_smoke_script_is_a_separate_project_on_other_ports():
    subprocess.run(["bash", "-n", str(SMOKE)], check=True)
    subprocess.run(["bash", "-n", str(INSTALLER)], check=True)
    assert os.access(SMOKE, os.X_OK) and os.access(INSTALLER, os.X_OK)
    text = SMOKE.read_text(encoding="utf-8")
    assert "PROJECT=carlegid-smoke" in text and 'compose -p "$PROJECT"' in text
    assert "down -v" in text and "trap cleanup EXIT" in text and "minutes" in text
    ports = [int(port) for port in re.findall(r"SMOKE_\w+_PORT:-(\d+)", text)]
    assert len(ports) == 3 and not set(ports) & set(range(8770, 8800))           # never the owner's CarlEgid
    assert "--ollama-url http://127.0.0.1:9" in text and "--gpu none" in text    # no model, no GPU
    help_text = subprocess.run(["bash", str(SMOKE), "--help"], capture_output=True, text=True, check=True).stdout
    assert "Expected duration" in help_text
