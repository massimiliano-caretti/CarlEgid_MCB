"""
Reusable environments (T46, engine/sandbox/environments): the project's .carlegid/environment.yaml parsed and validated
strictly; the setup key; the setup run once and cached (an image layer with a FAKE container engine, a cache folder
with bubblewrap) and never given a secret; every sandboxed run of an attempt planned in the environment (plan_for):
its network policy over any purpose, its secrets injected by name only (never in a command line, a log or describe()),
its resources. No real podman / docker / bubblewrap is needed; one test runs a real bubblewrap setup when it works.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.sandbox.core import container, detection
from engine.sandbox.core import limits as limits_module
from engine.sandbox.environments import setup as env_setup
from engine.sandbox.environments.runtime import RunEnvironment
from engine.sandbox.environments.spec import EnvironmentUnusable, find, parse_text, save_text
from engine.sandbox.network import proxy as net_proxy
from tests.unit.coding.workspace.test_agent_web_hooks import make_context

SECRET = "s3cr3t-value-never-logged"
IMAGE_ENV = """environments:
  web:
    base: python:3.12-slim
    setup: pip install -r requirements.txt
    env: {APP_MODE: test}
    secrets: [API_TOKEN]
    network: registries
    resources: {cpus: 1.5, memory_mb: 1024}
  host:
    setup: python -m venv $CARLEGID_ENV_CACHE/venv
"""


# --------------------------------------------------------------------------- #
# Parsing and validation
# --------------------------------------------------------------------------- #

def test_one_environment_or_several_and_the_defaults():
    single = parse_text("base: host\n")
    assert list(single) == ["default"] and single["default"].network == "none" and not single["default"].uses_container
    assert parse_text("") == {} and parse_text("# nothing\n") == {}
    several = parse_text(IMAGE_ENV)
    web = several["web"]
    assert web.uses_container and web.base == "python:3.12-slim" and web.env == (("APP_MODE", "test"),)
    assert web.secrets == ("API_TOKEN",) and web.cpus == 1.5 and web.memory_mb == 1024
    assert {"pypi.org", "registry.npmjs.org"} <= set(web.hosts())
    assert several["host"].base == "host" and several["host"].hosts() == ()
    domains = parse_text("network: [Example.org, '*.cdn.example.com']\n")["default"]
    assert domains.network == "domains" and domains.hosts() == ("*.cdn.example.com", "example.org")
    assert web.public()["secrets"] == ["API_TOKEN"] and "value" not in json.dumps(web.public())


@pytest.mark.parametrize("text", [
    "base: '--privileged'\n",                          # an option, not an image
    "base: 'ubuntu; rm -rf /'\n",
    "network: everything\n",
    "network: ['not a domain']\n",
    "network: ['127.0.0.1']\n",                         # an address is never a domain of the allow-list
    "env: {GITHUB_TOKEN: abc}\n",                       # a secret-looking name goes under secrets
    "env: {'1BAD': x}\n",
    "secrets: ['bad name']\n",
    "resources: {cpus: 0}\n",
    "resources: {memory_mb: 12}\n",
    "resources: {gpus: 1}\n",
    "setup_timeout_s: 99999\n",
    "privileged: true\n",                               # unknown keys are errors: a typo never widens a run
    "environments: {'bad name': {}}\n",
    "- a list\n",
    "base: [unclosed\n",
])
def test_invalid_files_are_refused(text):
    with pytest.raises(EnvironmentUnusable):
        parse_text(text)


def test_find_save_and_the_file_limits(tmp_path):
    with pytest.raises(EnvironmentUnusable, match="not defined"):
        find(tmp_path, "default")
    save_text(tmp_path, IMAGE_ENV)
    assert find(tmp_path, "web").name == "web"
    with pytest.raises(EnvironmentUnusable):
        save_text(tmp_path, "network: everything\n")
    assert find(tmp_path, "host").setup                              # the invalid text was not written
    with pytest.raises(EnvironmentUnusable):
        parse_text("x" * (70 * 1024))


# --------------------------------------------------------------------------- #
# The setup key
# --------------------------------------------------------------------------- #

def test_setup_key_changes_with_what_the_setup_depends_on_only(tmp_path):
    (tmp_path / "requirements.txt").write_text("requests==2.0\n")
    web = parse_text(IMAGE_ENV)["web"]
    key = env_setup.setup_key(web, tmp_path)
    assert key == env_setup.setup_key(web, tmp_path)
    secrets_changed = parse_text(IMAGE_ENV.replace("[API_TOKEN]", "[OTHER_TOKEN]"))["web"]
    resources_changed = parse_text(IMAGE_ENV.replace("cpus: 1.5", "cpus: 1"))["web"]
    assert env_setup.setup_key(secrets_changed, tmp_path) == key == env_setup.setup_key(resources_changed, tmp_path)
    assert env_setup.setup_key(parse_text(IMAGE_ENV.replace("pip install", "pip3 install"))["web"], tmp_path) != key
    assert env_setup.setup_key(parse_text(IMAGE_ENV.replace("network: registries", "network: none"))["web"], tmp_path) != key
    (tmp_path / "requirements.txt").write_text("requests==3.0\n")
    assert env_setup.setup_key(web, tmp_path) != key                    # a manifest changed: the setup runs again
    other = tmp_path / "other"
    other.mkdir()
    assert env_setup.setup_key(web, other) != env_setup.setup_key(web, tmp_path)
    assert env_setup.image_tag(web, tmp_path, key).startswith("localhost/carlegid-env-")


# --------------------------------------------------------------------------- #
# Setup with a fake container engine
# --------------------------------------------------------------------------- #

class FakeEngine:
    """The container engine as the setup and the probes see it (never real)."""

    def __init__(self, images=("python:3.12-slim",), setup_code=0):
        self.images, self.setup_code = set(images), setup_code
        self.calls: list[tuple[list[str], dict]] = []

    def probe(self, argv, **kwargs):                                    # subprocess.run: `image inspect`
        argv = [str(a) for a in argv]
        code = 0 if argv[1:3] == ["image", "inspect"] and argv[3] in self.images else 1
        return SimpleNamespace(returncode=code, stdout="" if kwargs.get("text") else b"", stderr="")

    async def runner(self, argv, cwd, env, timeout, log):
        self.calls.append((list(argv), dict(env)))
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a") as handle:
            handle.write("ran " + argv[1] + "\n")
        if argv[1] == "run":
            return self.setup_code
        if argv[1] == "commit":
            self.images.add(argv[3])
        if argv[1] == "pull":
            self.images.add(argv[2])
        return 0

    def verbs(self):
        return [argv[1] for argv, _ in self.calls]


@pytest.fixture()
def engine(monkeypatch, tmp_path):
    import shutil as shutil_module
    import subprocess

    fake = FakeEngine()
    monkeypatch.setattr(shutil_module, "which", lambda program: f"/usr/bin/{program}" if program == "podman" else None)
    monkeypatch.setattr(subprocess, "run", fake.probe)
    monkeypatch.setattr(detection, "_probe_cache", {})
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("API_TOKEN", SECRET)                              # in the engine's environment too
    return fake


def agent(**changes):
    return SimpleNamespace(**{"sandbox_container_engine": "auto", "python_executable": None, "sandbox_toolchains": [],
                              **changes})


def run(coro):
    return asyncio.run(coro)


def test_container_setup_is_committed_once_then_cached(engine, tmp_path, monkeypatch):
    monkeypatch.setattr(net_proxy, "endpoint_for", lambda hosts: None)        # the proxy did not start: offline
    project = tmp_path / "proj"
    project.mkdir()
    web = parse_text(IMAGE_ENV)["web"]
    logs = tmp_path / "logs"
    first = run(env_setup.ensure_setup(web, project, agent=agent(), log_dir=logs, runner=engine.runner))
    assert first.ok and not first.cached and first.image == env_setup.image_tag(web, project, first.key)
    assert engine.verbs() == ["run", "commit", "rm"]                    # the container never outlives the setup
    argv, env = engine.calls[0]
    assert "--pull" in argv and argv[argv.index("--pull") + 1] == "never" and "--cap-drop" in argv
    assert argv[argv.index("--network") + 1] == "none" and f"{project}:{project}:ro" in argv
    assert "APP_MODE=test" in argv and argv[-3:] == ["/bin/sh", "-c", "pip install -r requirements.txt"]
    # the setup never gets a secret: not in its command, not in its environment, so never in the image
    for call_argv, call_env in engine.calls:
        assert SECRET not in " ".join(call_argv) and "API_TOKEN" not in call_env and SECRET not in call_env.values()
    assert SECRET not in (logs / f"{env_setup.project_hash(project)}-web.log").read_text()
    again = run(env_setup.ensure_setup(web, project, agent=agent(), log_dir=logs, runner=engine.runner))
    assert again.ok and again.cached and again.image == first.image and engine.verbs() == ["run", "commit", "rm"]
    forced = run(env_setup.ensure_setup(web, project, agent=agent(), log_dir=logs, runner=engine.runner, force=True))
    assert forced.ok and not forced.cached and engine.verbs()[-3:] == ["run", "commit", "rm"]


def test_container_setup_failure_and_missing_base_image(engine, tmp_path):
    project = tmp_path / "proj"
    project.mkdir()
    web = parse_text(IMAGE_ENV.replace("network: registries", "network: none"))["web"]
    engine.setup_code = 2
    failed = run(env_setup.ensure_setup(web, project, agent=agent(), log_dir=tmp_path, runner=engine.runner))
    assert not failed.ok and "exit 2" in failed.detail and engine.verbs() == ["run", "rm"]   # nothing committed
    assert not any(image.startswith("localhost/") for image in engine.images)
    engine.images.clear()
    engine.calls.clear()
    detection._probe_cache.clear()                                      # the image was removed meanwhile
    with pytest.raises(EnvironmentUnusable, match="pull python:3.12-slim"):          # a task never pulls
        run(env_setup.ensure_setup(web, project, agent=agent(), log_dir=tmp_path, runner=engine.runner))
    assert engine.calls == []
    engine.setup_code = 0
    pulled = run(env_setup.ensure_setup(web, project, agent=agent(), log_dir=tmp_path, runner=engine.runner, pull=True))
    assert pulled.ok and engine.verbs() == ["pull", "run", "commit", "rm"]       # only when the person asks


def test_no_engine_installed_is_said_not_installed(tmp_path, monkeypatch):
    import shutil as shutil_module

    monkeypatch.setattr(shutil_module, "which", lambda program: None)
    monkeypatch.setattr(detection, "_probe_cache", {})
    with pytest.raises(EnvironmentUnusable, match="Podman"):
        run(env_setup.ensure_setup(parse_text(IMAGE_ENV)["web"], tmp_path, agent=agent(), log_dir=tmp_path,
                                   runner=FakeEngine().runner))


def test_host_setup_writes_only_its_cache_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("API_TOKEN", SECRET)
    monkeypatch.setattr(detection, "bwrap_works", lambda: True)
    monkeypatch.setattr(detection, "bwrap_path", lambda: "/usr/bin/bwrap")
    monkeypatch.setattr(limits_module, "systemd_scope_works", lambda: False)
    project = tmp_path / "proj"
    project.mkdir()
    host = parse_text(IMAGE_ENV)["host"]
    seen = []

    async def runner(argv, cwd, env, timeout, log):
        seen.append((argv, env))
        (Path(env["CARLEGID_ENV_CACHE"]) / "venv" / "bin").mkdir(parents=True)
        return 0

    result = run(env_setup.ensure_setup(host, project, agent=agent(), log_dir=tmp_path, runner=runner))
    assert result.ok and result.cache == env_setup.cache_folder(host, project, result.key)
    argv, env = seen[0]
    bound = [argv[i + 1] for i, part in enumerate(argv) if part == "--bind"]
    assert str(result.cache) in bound and str(project) not in bound        # the project is read-only
    assert "--unshare-net" in argv and "API_TOKEN" not in env
    cached = run(env_setup.ensure_setup(host, project, agent=agent(), log_dir=tmp_path, runner=runner))
    assert cached.cached and len(seen) == 1

    async def failing(argv, cwd, env, timeout, log):
        return 1

    failed = run(env_setup.ensure_setup(host, project, agent=agent(), log_dir=tmp_path, runner=failing, force=True))
    assert not failed.ok and not result.cache.exists()                 # no half-made cache is ever reused


def test_real_bubblewrap_setup_when_it_works(tmp_path, monkeypatch):
    if not detection.bwrap_works():
        pytest.skip("bubblewrap cannot isolate here")
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    project = tmp_path / "proj"
    project.mkdir()
    (project / "data.txt").write_text("hello")
    spec = parse_text('setup: cat data.txt > "$CARLEGID_ENV_CACHE/copied.txt" && ! touch data2.txt\n')["default"]
    result = run(env_setup.ensure_setup(spec, project, agent=agent(), log_dir=tmp_path))
    assert result.ok, env_setup.read_log(result.log)
    assert (result.cache / "copied.txt").read_text() == "hello" and not (project / "data2.txt").exists()


# --------------------------------------------------------------------------- #
# Runs of an attempt planned in the environment
# --------------------------------------------------------------------------- #

class View:
    """The services of an attempt as plan_for sees them (engine/agents/delegation/container_tasks.py)."""

    def __init__(self, base, environment):
        self._base, self.sandbox_environment = base, environment

    def __getattr__(self, name):
        return getattr(self._base, name)


def _plan(services, project, environment, **kwargs):
    from engine.sandbox.core import plan_for

    context, _ = make_context(View(services, environment), project_root=project)
    return plan_for(context, **kwargs)


def test_container_runs_get_the_policy_the_secrets_by_name_and_the_resources(services, engine, tmp_path, monkeypatch):
    def fake_endpoint(hosts):
        folder = tmp_path / "net"
        folder.mkdir(exist_ok=True)
        return net_proxy.Endpoint(folder, folder / "proxy.sock", None, hosts)

    monkeypatch.setattr(net_proxy, "endpoint_for", fake_endpoint)
    monkeypatch.setattr(detection, "bwrap_works", lambda: False)
    project = tmp_path / "proj"
    project.mkdir()
    web = parse_text(IMAGE_ENV)["web"]
    engine.images.add("localhost/carlegid-env-x:1")
    environment = RunEnvironment(web, image="localhost/carlegid-env-x:1", engine="/usr/bin/podman",
                                 secrets={"API_TOKEN": SECRET})
    for purpose, network in (("tests", None), ("install", None), ("script", True)):   # the call cannot widen it
        plan = _plan(services, project, environment, purpose=purpose, network=network)
        argv = plan.prefix
        assert plan.isolated and not plan.network and plan.container_image == "localhost/carlegid-env-x:1"
        assert argv[argv.index("--network") + 1] == "none" and "--cpus" in argv and "1024m" in argv
        assert ["-e", "API_TOKEN"] == argv[argv.index("API_TOKEN") - 1: argv.index("API_TOKEN") + 1]
        assert SECRET not in json.dumps(argv) and SECRET not in json.dumps(plan.describe())
        assert plan.environment()["API_TOKEN"] == SECRET                  # the engine reads it from its environment
        assert plan.limited_enforced and argv[argv.index("localhost/carlegid-env-x:1") + 1] == "python3"
        assert f"{tmp_path / 'net'}:{tmp_path / 'net'}:ro" in argv
        assert plan.describe()["environment"] == {"name": "web", "variables": sorted(environment.injected())}


def test_bubblewrap_runs_none_network_and_injected_variables(services, tmp_path, monkeypatch):
    monkeypatch.setattr(detection, "bwrap_works", lambda: True)
    monkeypatch.setattr(detection, "bwrap_path", lambda: "/usr/bin/bwrap")
    monkeypatch.setenv("API_TOKEN", "the-engine-own-value")
    project = tmp_path / "proj"
    project.mkdir()
    cache = tmp_path / "cache"
    (cache / "venv" / "bin").mkdir(parents=True)
    spec = parse_text("secrets: [API_TOKEN]\nenv: {MODE: ci}\n")["default"]
    environment = RunEnvironment(spec, cache=cache, secrets={"API_TOKEN": SECRET})
    plan = _plan(services, project, environment, purpose="install")       # an install too: no network
    argv = plan.prefix
    assert "--unshare-net" in argv and not plan.network and plan.limited_hosts == ()
    assert SECRET not in json.dumps(argv) and SECRET not in json.dumps(plan.describe())
    assert "API_TOKEN" not in [argv[i + 1] for i, part in enumerate(argv) if part == "--unsetenv"]
    env = plan.environment()
    assert env["API_TOKEN"] == SECRET and env["MODE"] == "ci" and env["PATH"].startswith(str(cache / "venv" / "bin"))
    assert str(cache) in [argv[i + 1] for i, part in enumerate(argv) if part == "--ro-bind"]   # read-only cache


def test_an_environment_that_cannot_isolate_refuses_its_runs(services, tmp_path, monkeypatch):
    monkeypatch.setattr(detection, "bwrap_works", lambda: False)
    monkeypatch.setattr(detection, "bwrap_path", lambda: None)
    project = tmp_path / "proj"
    project.mkdir()
    plan = _plan(services, project, RunEnvironment(parse_text("base: host\n")["default"]), purpose="tests")
    assert plan.refusal and container.is_refusal(plan.prefix) and "environment default" in plan.refusal


def test_plans_without_an_environment_are_unchanged(services, tmp_path):
    from engine.sandbox.core import plan_for

    context, _ = make_context(services, project_root=tmp_path)
    plan = plan_for(context, purpose="tests")
    assert plan.environment_name == "" and plan.injected_env == {} and "environment" not in plan.describe()


def test_cpu_limit_reaches_the_cgroup_scope(monkeypatch):
    monkeypatch.setattr(limits_module, "systemd_scope_works", lambda: True)
    monkeypatch.setattr(limits_module.sys, "platform", "linux")
    monkeypatch.setattr(shutil, "which", lambda program: None)
    wrapper, mechanisms = limits_module.limits_prefix(limits_module.ResourceLimits(cpus=1.5), "unit")
    assert "CPUQuota=150%" in wrapper and "systemd-scope" in mechanisms
    assert os.name != "posix" or "CPUQuota" not in " ".join(limits_module.limits_prefix(limits_module.ResourceLimits(), "u")[0])
