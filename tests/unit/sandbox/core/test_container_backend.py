"""
The optional container backend of the task sandbox (engine/sandbox/core/container.py, owner decision of 2026-10-14):

  - agent.sandbox_backend bubblewrap (default, unchanged) | container | auto, engine podman > docker;
  - the container command mirrors the task profile: mounts (read-write vs read-only), network, limits, no GPU by
    default, a per-project cache folder, no secrets, never a pull (`--pull never`);
  - a chosen container that is not ready REFUSES the run (fail closed, nothing runs) with the first-use message
    and the image size; the image is pulled only by pull_image(), the user's explicit step;
  - a run that times out or is cancelled removes its container by its carlegid.run label; the audit log records
    the backend, the container and the refusals;
  - the doctor reports engine, rootless and image.

The container engine is faked (no image is ever pulled); the last test runs a real container only when podman and
the image are already on this computer.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.sandbox import core as sb
from engine.maintenance.doctor_container import container_check
from engine.sandbox.core import container, detection

IMAGE = "docker.io/library/python:3.12-slim"


class FakeEngine:
    """podman / docker as subprocess.run sees them: images, info, ps, rm, pull (recorded, never real)."""

    def __init__(self, installed=("podman",), images=(IMAGE,), rootless=True, running=("c0ffee",)):
        self.installed, self.images, self.rootless, self.running = set(installed), set(images), rootless, list(running)
        self.calls: list[list[str]] = []

    def which(self, program):
        return f"/usr/bin/{program}" if program in self.installed else None

    def run(self, argv, **kwargs):
        argv = [str(a) for a in argv]
        self.calls.append(argv)
        code, out = 1, ""
        if Path(argv[0]).name in self.installed:
            verb = argv[1]
            if verb == "image" and argv[2] == "inspect":
                code = 0 if argv[3] in self.images else 1
            elif verb == "info":
                code, out = 0, ("true" if self.rootless else "false") if argv[0].endswith("podman") else \
                    ('["name=seccomp","name=rootless"]' if self.rootless else '["name=seccomp"]')
            elif verb == "ps":
                code, out = 0, "\n".join(self.running)
            elif verb in ("rm", "pull"):
                code = 0
                if verb == "pull":
                    self.images.add(argv[2])
        return SimpleNamespace(returncode=code, stdout=out if kwargs.get("text") else out.encode(), stderr="")

    def verbs(self, verb):
        return [c for c in self.calls if len(c) > 1 and c[1] == verb]


@pytest.fixture()
def engine(monkeypatch, tmp_path):
    fake = FakeEngine()
    monkeypatch.setattr(shutil, "which", fake.which)
    monkeypatch.setattr(subprocess, "run", fake.run)
    monkeypatch.setattr(detection, "_probe_cache", {})
    monkeypatch.setattr(detection, "bwrap_works", lambda: False)
    monkeypatch.setattr(detection, "bwrap_path", lambda: None)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg-cache"))
    return fake


def agent(**changes):
    values = dict(sandbox="task", sandbox_backend="container", sandbox_container="auto", sandbox_container_image=IMAGE,
                  sandbox_container_engine="auto", sandbox_container_gpu=False, python_executable=None, sandbox_toolchains=[])
    return SimpleNamespace(**{**values, **changes})


def value_after(argv, option):
    return [argv[i + 1] for i, part in enumerate(argv[:-1]) if part == option]


# --------------------------------------------------------------------------- #
# Command construction
# --------------------------------------------------------------------------- #

def test_container_command_mirrors_the_task_profile(engine, tmp_path, monkeypatch):
    monkeypatch.setenv("GH_TOKEN", "secret-value")
    workspace, project, extra, docs = (tmp_path / name for name in ("ws", "proj", "out", "docs"))
    for folder in (workspace, project, docs):
        folder.mkdir()
    limits = sb.ResourceLimits(cpu_s=60, memory_mb=1024, open_files=256, processes=64, file_size_mb=100)
    argv = sb.sandbox_prefix("task", workspace, extra_writable=[project, extra], readable=[docs], network=False,
                             agent=agent(), limits=limits, project=project, cwd=project)
    assert argv[:3] == ["/usr/bin/podman", "run", "--rm"] and argv[-1] == IMAGE
    assert value_after(argv, "--pull") == ["never"] and value_after(argv, "--network") == ["none"]
    assert value_after(argv, "--cap-drop") == ["ALL"] and "no-new-privileges" in argv
    assert value_after(argv, "--userns") == ["keep-id"] and "--user" not in argv
    # read-write: workspace, project, the approved folder (created); read-only: the approved read
    volumes = value_after(argv, "-v")
    for folder in (workspace, project, extra):
        assert f"{folder.resolve()}:{folder.resolve()}" in volumes
    assert f"{docs.resolve()}:{docs.resolve()}:ro" in volumes and extra.is_dir()
    assert not any(v.startswith(f"{project.resolve()}:") and v.endswith(":ro") for v in volumes)
    # limits: memory without swap, processes, CPU time, open files, file size
    assert value_after(argv, "--memory") == ["1024m"] and value_after(argv, "--memory-swap") == ["1024m"]
    assert value_after(argv, "--pids-limit") == ["64"]
    assert set(value_after(argv, "--ulimit")) == {"cpu=60:65", "nofile=256:256", f"fsize={100 * 2**20}:{100 * 2**20}"}
    # per-project cache folder, environment without secrets, starting folder, GPU off, the run label
    cache = container.cache_dir(project)
    assert f"{cache}:{container.CACHE_MOUNT}" in volumes and cache.is_relative_to(tmp_path / "xdg-cache")
    env = value_after(argv, "-e")
    assert f"PIP_CACHE_DIR={container.CACHE_MOUNT}/pip" in env and "CARLEGID_NETWORK=off" in env
    assert not any("secret-value" in part or "GH_TOKEN" in part for part in argv)
    assert value_after(argv, "-w") == [str(project.resolve())]
    assert "--gpus" not in argv and "--device" not in argv
    assert container.run_id_of(argv)
    online = sb.sandbox_prefix("task", workspace, network=True, agent=agent(), project=project)
    assert "--network" not in online and "CARLEGID_NETWORK=on" in value_after(online, "-e")
    assert container.cache_dir(project) != container.cache_dir(workspace)          # one cache per project


def test_docker_runs_as_the_user_and_gpu_needs_the_setting(engine, tmp_path):
    engine.installed = {"docker"}
    argv = sb.sandbox_prefix("task", tmp_path, agent=agent(), gpu=True)
    assert argv[0] == "/usr/bin/docker" and value_after(argv, "--user") and "--gpus" not in argv
    assert value_after(sb.sandbox_prefix("task", tmp_path, agent=agent(sandbox_container_gpu=True), gpu=True),
                       "--gpus") == ["all"]


def test_engine_choice_podman_first_or_as_set(engine):
    engine.installed = {"podman", "docker"}
    assert container.engine_for(agent()) == "/usr/bin/podman"
    assert container.engine_for(agent(sandbox_container_engine="docker")) == "/usr/bin/docker"
    engine.installed = {"docker"}
    assert container.engine_for(agent()) == "/usr/bin/docker"
    assert container.engine_for(agent(sandbox_container_engine="podman")) is None


# --------------------------------------------------------------------------- #
# Backend selection: bubblewrap (default) | container | auto
# --------------------------------------------------------------------------- #

def test_default_backend_is_unchanged(engine, monkeypatch, tmp_path):
    from engine.core.settings import AgentSettings

    defaults = AgentSettings()
    assert defaults.sandbox_backend == "bubblewrap" and defaults.sandbox_container_engine == "auto"
    assert defaults.sandbox_container_gpu is False and defaults.sandbox_container_image == IMAGE
    monkeypatch.setattr(detection, "bwrap_works", lambda: True)
    assert container.select_backend(agent(sandbox_backend="bubblewrap")) == (container.USE_BUBBLEWRAP, "")
    # the earlier fallback is kept: no bubblewrap, image already there -> container; sandbox_container off -> none
    monkeypatch.setattr(detection, "bwrap_works", lambda: False)
    assert container.select_backend(agent(sandbox_backend="bubblewrap"))[0] == container.USE_CONTAINER
    assert container.select_backend(agent(sandbox_backend="bubblewrap", sandbox_container="off"))[0] == container.USE_NONE
    assert container.select_backend(agent(sandbox_backend="nonsense"))[0] == container.USE_CONTAINER   # = bubblewrap


def test_auto_prefers_bubblewrap_then_the_container(engine, monkeypatch):
    monkeypatch.setattr(detection, "bwrap_works", lambda: True)
    assert container.select_backend(agent(sandbox_backend="auto"))[0] == container.USE_BUBBLEWRAP
    monkeypatch.setattr(detection, "bwrap_works", lambda: False)
    assert container.select_backend(agent(sandbox_backend="auto"))[0] == container.USE_CONTAINER
    engine.installed = set()
    assert container.select_backend(agent(sandbox_backend="auto")) == (container.USE_NONE, "")   # limits only
    assert sb.runs_unisolated(agent(sandbox_backend="auto")) and not sb.isolation_available(agent(sandbox_backend="auto"))


def test_container_backend_wins_over_a_working_bubblewrap(engine, monkeypatch, tmp_path):
    monkeypatch.setattr(detection, "bwrap_works", lambda: True)
    monkeypatch.setattr(detection, "bwrap_path", lambda: "/usr/bin/bwrap")
    assert sb.sandbox_prefix("task", tmp_path, agent=agent())[0] == "/usr/bin/podman"
    # the compatibility profile keeps bubblewrap
    first = sb.sandbox_prefix("workspace", tmp_path, agent=agent())[0]
    assert first == "/usr/bin/bwrap" or first.endswith(("bwrap-seccomp.sh", "bwrap-scoped.sh"))     # SEC-3, SBX-IPC-2


# --------------------------------------------------------------------------- #
# Refusals (fail closed) and the first-use download
# --------------------------------------------------------------------------- #

def test_refusals_when_the_chosen_container_is_not_ready(engine):
    engine.images = set()
    use, text = container.select_backend(agent())
    assert use == container.USE_REFUSED and IMAGE in text and "about 43 MB" in text and "podman pull" in text
    assert container.select_backend(agent(sandbox_backend="auto"))[0] == container.USE_REFUSED
    engine.installed = set()
    use, text = container.select_backend(agent())
    assert use == container.USE_REFUSED and "neither podman nor docker" in text
    assert not sb.runs_unisolated(agent()) and not sb.isolation_available(agent())   # refused, never unisolated
    assert not engine.verbs("pull")


def test_the_refusal_prefix_runs_nothing(engine, tmp_path):
    engine.images = set()
    prefix = sb.sandbox_prefix("task", tmp_path, agent=agent())
    assert container.is_refusal(prefix) and sb._backend_name(prefix) == "refused"
    marker = tmp_path / "ran"
    done = subprocess.Popen([*prefix, "/bin/sh", "-c", f"touch {marker}"], stderr=subprocess.PIPE, text=True)
    _, err = done.communicate(timeout=30)
    assert done.returncode == 126 and "sandbox refused" in err and not marker.exists()


def test_status_offers_the_download_and_never_pulls(engine, monkeypatch):
    engine.images = set()
    status = sb.sandbox_status(agent())
    assert status["backend"] == "refused" and not status["isolation"]
    assert status["warning_code"] == "container_refused" and "refused" in status["refusal"]
    box = status["container"]
    assert box["pull_offer"] and box["hint"] == f"podman pull {IMAGE}" and box["image_size_mb"] == 43
    assert box["rootless"] is True and not box["image_present"]
    assert not engine.verbs("pull")
    # bubblewrap working, default backend: nothing offered
    detection._probe_cache.clear()
    monkeypatch.setattr(detection, "bwrap_works", lambda: True)
    quiet = sb.sandbox_status(agent(sandbox_backend="bubblewrap"))
    assert quiet["backend"] == "bubblewrap" and "hint" not in quiet["container"] and not quiet["warning"]


def test_pull_image_is_the_only_download(engine):
    engine.images = set()
    assert not container.image_present("/usr/bin/podman", IMAGE)
    result = container.pull_image(agent())
    assert result["ok"] and result["size_mb"] == 43 and engine.verbs("pull") == [["/usr/bin/podman", "pull", IMAGE]]
    assert container.select_backend(agent())[0] == container.USE_CONTAINER       # the cache was refreshed
    again = container.pull_image(agent())
    assert again["detail"] == "already present" and len(engine.verbs("pull")) == 1
    engine.installed = set()
    assert not container.pull_image(agent())["ok"]


# --------------------------------------------------------------------------- #
# Runs: refusal, per-run label, cleanup on timeout / cancel, audit records
# --------------------------------------------------------------------------- #

def context_for(services, tmp_path, **settings):
    from engine.tools.framework.base import ToolContext

    for key, value in {**vars(agent()), **settings}.items():
        if key != "python_executable":
            setattr(services.settings.agent, key, value)
    project = tmp_path / "proj"
    project.mkdir(exist_ok=True)
    conversation = services.conversations.create_conversation()

    async def ignore(event):
        pass

    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=ignore,
                       project_root=project, restricted=False, computer_access=True)


def audit(workspace: Path) -> list[dict]:
    log = workspace / "logs" / sb.RUN_LOG_NAME
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]


@pytest.fixture()
def no_host_limits(monkeypatch):
    monkeypatch.setattr(sb.limits, "limits_prefix", lambda limits, unit=None: ([], []))


def test_refused_plan_records_and_never_runs(services, engine, tmp_path, no_host_limits, monkeypatch):
    from engine.sandbox.core import process as execution            # where the sandbox runner starts programs

    engine.images = set()
    context = context_for(services, tmp_path)
    plan = sb.plan_for(context, purpose=sb.PURPOSE_SCRIPT)
    assert plan.refusal and not plan.isolated and plan.mechanisms == ["refused"]

    async def must_not_run(*args, **kwargs):
        raise AssertionError("a refused plan must not start anything")

    monkeypatch.setattr(execution, "run_process", must_not_run)
    run = asyncio.run(sb.run_sandboxed(plan, ["python", "-c", "print(1)"], tmp_path, 30, workspace=tmp_path, label="t"))
    assert run.code == 126 and "sandbox refused" in run.output
    entry = audit(tmp_path)[-1]
    assert entry["exit_reason"].startswith("refused") and entry["refusal"] == plan.refusal


def container_plan(services, tmp_path):
    plan = sb.plan_for(context_for(services, tmp_path), purpose=sb.PURPOSE_SCRIPT)
    plan.net_context = None                     # no deletion snapshot in these unit tests
    assert plan.container_engine == "/usr/bin/podman" and plan.isolated and "container:podman" in plan.mechanisms
    return plan


def test_each_run_gets_its_label_and_the_callers_variables(services, engine, tmp_path, no_host_limits, monkeypatch):
    from engine.sandbox.core import process as execution            # where the sandbox runner starts programs

    plan = container_plan(services, tmp_path)
    seen = []

    async def fake_run(command, cwd, timeout_s, **kwargs):
        seen.append(command)
        return 0, "ok"

    monkeypatch.setattr(execution, "run_process", fake_run)
    for _ in range(2):
        asyncio.run(sb.run_sandboxed(plan, ["python", "x.py"], tmp_path, 30, workspace=tmp_path, label="script",
                                     extra_env={"PYTHONPATH": "/lib", "API_KEY": "nope"}))
    labels = [container.run_id_of(argv) for argv in seen]
    assert all(labels) and labels[0] != labels[1] and plan.container_run not in labels
    assert "PYTHONPATH=/lib" in value_after(seen[0], "-e") and not any("nope" in part for part in seen[0])
    assert seen[0][-2:] == ["python", "x.py"] and not engine.verbs("rm")       # a normal exit: --rm is enough
    entry = audit(tmp_path)[-1]
    assert entry["container"]["engine"] == "podman" and entry["container"]["image"] == IMAGE
    assert entry["container_run"] == labels[1] and "container:podman" in entry["mechanisms"]


def test_timeout_and_cancel_remove_the_container(services, engine, tmp_path, no_host_limits, monkeypatch):
    from engine.sandbox.core import process as execution            # where the sandbox runner starts programs

    plan = container_plan(services, tmp_path)

    async def timed_out(command, cwd, timeout_s, **kwargs):
        return -1, "Timed out after 1 seconds: process terminated."

    monkeypatch.setattr(execution, "run_process", timed_out)
    run = asyncio.run(sb.run_sandboxed(plan, ["sleep", "100"], tmp_path, 1, workspace=tmp_path))
    assert run.exit_reason == sb.EXIT_TIMEOUT
    ps = engine.verbs("ps")[-1]
    assert ps[-1] == f"label={container.RUN_LABEL}={audit(tmp_path)[-1]['container_run']}"
    assert engine.verbs("rm")[-1] == ["/usr/bin/podman", "rm", "-f", "c0ffee"]

    async def cancelled(command, cwd, timeout_s, **kwargs):
        raise asyncio.CancelledError

    monkeypatch.setattr(execution, "run_process", cancelled)
    removed = len(engine.verbs("rm"))
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(sb.run_sandboxed(plan, ["sleep", "100"], tmp_path, 30, workspace=tmp_path))
    assert len(engine.verbs("rm")) == removed + 1
    # a long-lived session stopped: its plan's containers go too
    assert plan.release_container() == 1 and engine.verbs("ps")[-1][-1] == f"label={container.RUN_LABEL}={plan.container_run}"


def test_shell_session_close_releases_the_container(engine):
    from engine.coding.workspace.shell_sessions import release_container

    released = []
    plan = SimpleNamespace(container_engine="/usr/bin/podman", release_container=lambda: released.append(1))
    asyncio.run(release_container(plan))
    asyncio.run(release_container(SimpleNamespace()))            # bubblewrap plans: nothing to do
    assert released == [1]


def test_download_endpoint_pulls_only_on_the_owners_request(isolated_settings, monkeypatch):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    asked, outcome = [], {"ok": True, "detail": "", "engine": "podman", "image": IMAGE, "size_mb": 43}
    monkeypatch.setattr(container, "pull_image", lambda agent=None: asked.append(agent) or dict(outcome))
    monkeypatch.setattr(sb, "sandbox_status", lambda settings=None: {"backend": "container"})
    application = create_app()
    with TestClient(application, client=("127.0.0.1", 50000)) as client:
        assert client.get("/api/permission-rules/grants").status_code == 200 and not asked     # status never pulls
        done = client.post("/api/permission-rules/sandbox-image")
        assert done.status_code == 200 and done.json()["sandbox"]["backend"] == "container" and len(asked) == 1
        outcome.update(ok=False, detail="network unreachable")
        failed = client.post("/api/permission-rules/sandbox-image")
        assert failed.status_code == 502 and "network unreachable" in failed.json()["detail"]


# --------------------------------------------------------------------------- #
# Doctor
# --------------------------------------------------------------------------- #

def test_doctor_reports_engine_rootless_and_image(engine):
    services = SimpleNamespace(settings=SimpleNamespace(agent=agent()))
    ready = container_check(services)
    assert ready["status"] == "ok" and "podman" in ready["detail"] and "rootless" in ready["detail"]
    engine.images = set()
    detection._probe_cache.clear()
    missing = container_check(services)
    assert missing["status"] == "warn" and "43" in missing["detail"] and missing["hint"] == f"podman pull {IMAGE}"
    optional = container_check(SimpleNamespace(settings=SimpleNamespace(agent=agent(sandbox_backend="bubblewrap"))))
    assert optional["status"] == "info"
    engine.installed = {"docker"}
    engine.rootless = False
    engine.images = {IMAGE}
    detection._probe_cache.clear()
    rootful = container_check(services)
    assert rootful["status"] == "warn" and "root" in rootful["detail"]
    engine.installed = set()
    assert container_check(services)["status"] == "fail"
    assert container_check(SimpleNamespace(settings=SimpleNamespace(agent=agent(sandbox_backend="bubblewrap")))) is None


# --------------------------------------------------------------------------- #
# Optional: a real container, only when podman and the image are already here (never pulled)
# --------------------------------------------------------------------------- #

def _image_here() -> bool:
    podman = shutil.which("podman")
    if not podman or not sys.platform.startswith("linux"):
        return False
    try:
        return subprocess.run([podman, "image", "inspect", IMAGE], capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


@pytest.mark.skipif(not _image_here(), reason="podman or the sandbox image is not on this computer (never pulled by tests)")
def test_real_container_writes_only_the_workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(detection, "_probe_cache", {})
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg-cache"))
    prefix = sb.sandbox_prefix("task", tmp_path, agent=agent(sandbox_container_engine="podman"), network=False,
                               limits=sb.ResourceLimits(cpu_s=60, memory_mb=512, open_files=256, processes=64, file_size_mb=10))
    script = "import pathlib, os; pathlib.Path('out.txt').write_text('hi'); print(os.environ.get('CARLEGID_SANDBOX'))"
    done = subprocess.run([*prefix, "python3", "-c", script], cwd=tmp_path, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "container" and (tmp_path / "out.txt").read_text() == "hi"
