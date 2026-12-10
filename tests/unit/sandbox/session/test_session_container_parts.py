"""
The session container's parts (PC-3.1, engine/sandbox/session/), with a fake `podman` on PATH that records every
command line (tests/support/fake_container_runtime.py): no real container runs, nothing is pulled or built.

  - the declaration: devcontainer.json (comments, trailing commas, "build" -> the tag and the person's command),
    .carlegid/sandbox.yaml (strict keys, read-only mounts as bubblewrap shows them, no secret variables), the default;
  - the exact `podman run -d` line: labels, no capabilities, no new privileges, keep-id, network none, only the
    project and the chat's folder read-write, the cache volume as HOME, the limits, never a pull;
  - the registry: one start then reuse, the networked twin, setup once, idle stop (never a busy one), the chat's
    end, the cleanup at start of a previous run's containers (and only this engine's), a missing image (the pull
    command, nothing run), a name already in use, Docker's user mapping.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from engine.sandbox.core.limits import ResourceLimits
from engine.sandbox.session import commands, manager as manager_module
from engine.sandbox.session.declared import Declaration, declaration, strip_jsonc
from engine.sandbox.session.manager import SessionContainers, Wanted
from tests.support.fake_container_runtime import install

IMAGE = "docker.io/library/python:3.12-slim"


def value_after(argv: list[str], option: str) -> list[str]:
    return [argv[i + 1] for i, part in enumerate(argv[:-1]) if part == option]


@pytest.fixture()
def fake(tmp_path, monkeypatch):
    return install(tmp_path, monkeypatch, images=(IMAGE,))


@pytest.fixture()
def registry(tmp_path):
    made = SessionContainers()
    made.configure(tmp_path / "data")
    (tmp_path / "data").mkdir()
    return made


def wanted(tmp_path: Path, fake, *, chat="chat-1", network=False, declared: Declaration | None = None,
           limits=None) -> Wanted:
    project, workspace = tmp_path / "project", tmp_path / "workspace" / chat
    project.mkdir(exist_ok=True)
    workspace.mkdir(parents=True, exist_ok=True)
    return Wanted(chat, project, workspace, (), declared or Declaration(IMAGE, "default"), network,
                  str(fake.program), limits=limits, setup_timeout_s=30)


# --------------------------------------------------------------------------- #
# The declaration
# --------------------------------------------------------------------------- #

def test_devcontainer_json_with_comments_and_trailing_commas(tmp_path):
    folder = tmp_path / "app" / ".devcontainer"
    folder.mkdir(parents=True)
    (folder / "devcontainer.json").write_text('{\n  // the image\n  "image": "ghcr.io/acme/dev:1.2", /* why */\n'
                                              '  "features": {"x": {},},\n  "url": "http://a//b",\n}\n')
    declared = declaration(tmp_path / "app", IMAGE)
    assert (declared.image, declared.source, declared.file) == ("ghcr.io/acme/dev:1.2", "devcontainer",
                                                                ".devcontainer/devcontainer.json")
    assert json.loads(strip_jsonc('{"a": "x//y", "b": [1,],}')) == {"a": "x//y", "b": [1]}


def test_a_devcontainer_build_is_never_built_only_named(tmp_path):
    folder = tmp_path / "My App" / ".devcontainer"
    folder.mkdir(parents=True)
    (folder / "devcontainer.json").write_text('{"build": {"dockerfile": "Dockerfile", "context": ".."}}')
    declared = declaration(tmp_path / "My App", IMAGE)
    assert declared.image == "localhost/carlegid-devcontainer-my-app:latest"
    assert declared.build.startswith("podman build -t localhost/carlegid-devcontainer-my-app:latest -f ")
    assert declared.build.endswith(f"{folder}/..") and declared.source == "devcontainer"


def test_sandbox_yaml_gives_image_mounts_env_and_setup(tmp_path):
    project, outside = tmp_path / "proj", tmp_path / "datasets"
    (project / ".carlegid").mkdir(parents=True)
    (project / "fixtures").mkdir()
    outside.mkdir()
    (project / ".carlegid" / "sandbox.yaml").write_text(
        f"image: docker.io/library/node:22-slim\nmounts: [fixtures, {outside}, /nowhere/at/all]\n"
        "env: {LANG: C.UTF-8, RETRIES: 3}\nsetup:\n  - pip install --user -e .\n  - '# a comment'\n")
    declared = declaration(project, IMAGE)
    assert (declared.image, declared.source, declared.file) == ("docker.io/library/node:22-slim", "sandbox.yaml",
                                                                ".carlegid/sandbox.yaml")
    assert declared.mounts == (str(project / "fixtures"), str(outside))
    assert declared.refused == ("/nowhere/at/all: not found",)
    assert declared.env == (("LANG", "C.UTF-8"), ("RETRIES", "3")) and declared.setup == ("pip install --user -e .",)


@pytest.mark.parametrize("text, problem", [
    ("image: x\nnetwork: on\n", "unknown key network"),
    ("env: {GITHUB_TOKEN: abc}\n", "GITHUB_TOKEN is not allowed"),
    ("env: {HOME: /root}\n", "HOME is not allowed"),
    ("image: '--privileged'\n", "is not valid"),
    ("setup: 3\n", "setup must be a list"),
])
def test_a_sandbox_yaml_with_an_error_is_not_used_at_all(tmp_path, text, problem):
    (tmp_path / ".carlegid").mkdir()
    (tmp_path / ".carlegid" / "sandbox.yaml").write_text(text)
    declared = declaration(tmp_path, IMAGE)
    assert problem in declared.error and declared.image == IMAGE and not declared.env and not declared.setup


def test_mounts_never_reach_home_or_keys(tmp_path, monkeypatch):
    home = tmp_path / "home"
    for folder in (home / ".ssh", home / "notes", home / ".rustup", tmp_path / "proj" / ".carlegid"):
        folder.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    (tmp_path / "proj" / ".carlegid" / "sandbox.yaml").write_text(f"mounts: [{home}/.ssh, {home}/notes, "
                                                                   f"{home}/.rustup, {home}]\n")
    declared = declaration(tmp_path / "proj", IMAGE, lambda: [home / ".rustup"])
    assert declared.mounts == (str(home / ".rustup"),)
    assert [item.split(": ", 1)[1] for item in declared.refused] == [
        "keys and credentials are never mounted", "inside your home folder (add it to agent.sandbox_toolchains to "
        "allow it)", "the root, your home folder or a folder that holds it"]


def test_without_any_image_the_declaration_says_so(tmp_path):
    assert "no image" in declaration(tmp_path, "").error


# --------------------------------------------------------------------------- #
# The command lines
# --------------------------------------------------------------------------- #

def test_the_run_line_mounts_only_the_session_folders_offline_as_the_user(tmp_path, fake, registry):
    limits = ResourceLimits(memory_mb=2048, processes=256, open_files=1024, file_size_mb=100, cpus=2)
    outcome = registry.ensure(wanted(tmp_path, fake, limits=limits))
    assert outcome.container is not None, outcome
    run = fake.calls("run")[0]
    name, instance = outcome.container.spec.name, registry.instance
    assert run[:9] == ["run", "-d", "--name", name, "--init", "--pull", "never", "--label", "carlegid.sandbox=1"]
    assert value_after(run, "--label") == ["carlegid.sandbox=1", f"carlegid.session={instance}",
                                           f"carlegid.chat={outcome.container.spec.chat}", "carlegid.project=project"]
    assert "chat-1" not in name + " ".join(value_after(run, "--label"))      # the chat's id: hashed in name, labels
    assert value_after(run, "--cap-drop") == ["ALL"] and value_after(run, "--security-opt") == ["no-new-privileges"]
    assert value_after(run, "--userns") == ["keep-id"] and value_after(run, "--network") == ["none"]
    assert value_after(run, "--tmpfs") == ["/tmp", "/var/tmp"]
    assert value_after(run, "--memory") == ["2048m"] and value_after(run, "--pids-limit") == ["256"]
    assert value_after(run, "--cpus") == ["2"]
    assert value_after(run, "--ulimit") == ["nofile=1024:1024", "fsize=104857600:104857600"]
    project, workspace = tmp_path / "project", tmp_path / "workspace" / "chat-1"
    assert value_after(run, "-v") == [f"{outcome.container.spec.volume}:/var/cache/carlegid",
                                      f"{project}:{project}", f"{workspace}:{workspace}"]
    assert not any(str(Path.home()) == part.split(":")[0] for part in value_after(run, "-v"))
    env = dict(item.split("=", 1) for item in value_after(run, "-e"))
    assert env["HOME"] == "/var/cache/carlegid/home" and env["PIP_CACHE_DIR"] == "/var/cache/carlegid/pip"
    assert env["CARLEGID_NETWORK"] == "off" and env["CARLEGID_SANDBOX"] == "container"
    assert env["PATH"] == "/var/cache/carlegid/home/.local/bin:/usr/local/bin:/usr/bin:/bin"
    assert run[-7:] == ["-w", str(project), "--entrypoint", "/bin/sh", IMAGE, "-c", commands.KEEP_ALIVE]
    assert not fake.calls("pull") and not fake.calls("build")


def test_exec_prefix_and_the_kill_of_one_command():
    prefix = commands.exec_prefix("/usr/bin/podman", "carlegid-x", Path("/p/src"), "m1", {"A": "1"})
    assert prefix == ["/usr/bin/podman", "exec", "-i", "-w", "/p/src", "-e", "CARLEGID_EXEC=m1", "-e", "A=1",
                      "carlegid-x"]
    assert commands.with_mark(prefix, "m2")[6] == "CARLEGID_EXEC=m2"
    kill = commands.kill_marked("/usr/bin/podman", "carlegid-x", "m2")
    assert kill[:5] == ["/usr/bin/podman", "exec", "carlegid-x", "/bin/sh", "-c"] and kill[-1] == "CARLEGID_EXEC=m2"


def test_a_host_python_becomes_the_images_and_other_host_programs_are_refused(tmp_path):
    spec = commands.ContainerSpec("/usr/bin/podman", "n", IMAGE, "i", "c", tmp_path / "p", tmp_path / "w")
    assert commands.translated_program(["/home/u/miniforge3/envs/x/bin/python", "-m", "pytest"], spec) == \
        ["python3", "-m", "pytest"]
    assert commands.translated_program(["/usr/bin/git", "status"], spec) == ["/usr/bin/git", "status"]
    assert commands.translated_program(["pytest", "-q"], spec) == ["pytest", "-q"]
    assert commands.translated_program([str(tmp_path / "p" / ".venv/bin/tool")], spec) is not None
    assert commands.translated_program(["/home/u/.cargo/bin/cargo", "test"], spec) is None


# --------------------------------------------------------------------------- #
# The registry: start, reuse, twin, setup, idle, the chat's end, cleanup at start
# --------------------------------------------------------------------------- #

def test_one_start_then_reuse_and_a_networked_twin(tmp_path, fake, registry):
    first = registry.ensure(wanted(tmp_path, fake)).container
    again = registry.ensure(wanted(tmp_path, fake)).container
    assert first is again and len(fake.calls("run")) == 1
    twin = registry.ensure(wanted(tmp_path, fake, network=True)).container
    assert twin.spec.name == first.spec.name + "-net" and "--network" not in fake.calls("run")[1]
    assert twin.spec.volume == first.spec.volume                 # the same caches
    marker = json.loads(registry.marker.read_text())
    assert sorted(marker["containers"]) == sorted([first.spec.name, twin.spec.name])
    assert sorted(fake.running()) == sorted([first.spec.name, twin.spec.name])


def test_a_changed_declaration_gives_a_new_container(tmp_path, fake, registry):
    first = registry.ensure(wanted(tmp_path, fake)).container
    changed = Declaration(IMAGE, "sandbox.yaml", env=(("LANG", "C"),))
    second = registry.ensure(wanted(tmp_path, fake, declared=changed)).container
    assert second is not first and fake.calls("rm")[0] == ["rm", "-f", first.spec.name]
    assert fake.running() == [second.spec.name]


def test_setup_runs_once_per_container_and_its_failure_is_said(tmp_path, fake, registry):
    declared = Declaration(IMAGE, "sandbox.yaml", setup=("echo one > made.txt", "echo two >> made.txt"))
    container = registry.ensure(wanted(tmp_path, fake, declared=declared)).container
    registry.ensure(wanted(tmp_path, fake, declared=declared))
    setups = [call for call in fake.calls("exec") if call[1:4] == ["-i", "-w", str(tmp_path / "project")]]
    assert [call[-1] for call in setups] == ["echo one > made.txt", "echo two >> made.txt"]
    assert (tmp_path / "project" / "made.txt").read_text() == "one\ntwo\n" and container.setup_s >= 0
    fake.change(fail_setup="exit 7")
    broken = Declaration(IMAGE, "sandbox.yaml", setup=("exit 7",))
    outcome = registry.ensure(wanted(tmp_path, fake, chat="chat-2", declared=broken))
    assert outcome.container is None and outcome.reason == manager_module.SETUP_FAILED
    assert "`exit 7` ended with exit 3" in outcome.detail and outcome.detail.endswith("setup refused by the fake")
    assert len(fake.running()) == 1                              # the failed one was removed


def test_a_missing_image_is_never_pulled(tmp_path, fake, registry):
    fake.change(images=[])
    outcome = registry.ensure(wanted(tmp_path, fake))
    assert outcome.container is None and outcome.reason == manager_module.IMAGE_MISSING
    assert outcome.detail == f"podman pull {IMAGE}"
    assert not fake.calls("run") and not fake.calls("pull") and not fake.calls("build")
    built = Declaration("localhost/carlegid-devcontainer-app:latest", "devcontainer", build="podman build -t x .")
    outcome = registry.ensure(wanted(tmp_path, fake, chat="chat-2", declared=built))
    assert (outcome.reason, outcome.detail) == (manager_module.BUILD_NEEDED, "podman build -t x .")


def test_idle_containers_stop_but_never_a_busy_one(tmp_path, fake, registry):
    idle = registry.ensure(wanted(tmp_path, fake)).container
    busy = registry.ensure(wanted(tmp_path, fake, chat="chat-2")).container
    registry.acquire(busy)
    idle.last_used = busy.last_used = 0
    assert registry.close_idle(60) == 1
    assert fake.running() == [busy.spec.name] and registry.count() == 1
    registry.release(busy)
    busy.last_used = 0
    assert registry.close_idle(60) == 1 and fake.running() == [] and not registry.marker.exists()


def test_the_chats_end_and_the_engines_stop_remove_its_containers(tmp_path, fake, registry):
    registry.ensure(wanted(tmp_path, fake))
    registry.ensure(wanted(tmp_path, fake, network=True))
    other = registry.ensure(wanted(tmp_path, fake, chat="chat-2")).container
    assert registry.close_conversation("chat-1") == 2 and fake.running() == [other.spec.name]
    assert registry.close_all() == 1 and fake.running() == []


def test_cleanup_at_start_removes_only_this_engines_leftovers(tmp_path, fake, registry):
    fake.add_container("carlegid-old-1", **{"carlegid.session": registry.instance})
    fake.add_container("carlegid-staging-1", **{"carlegid.session": "another-data-folder"})
    fake.add_container("someone-else", app="x")
    ours = registry.ensure(wanted(tmp_path, fake)).container        # started before the first tick: it stays
    assert registry.cleanup_stale(str(fake.program)) == 1
    assert fake.running() == sorted([ours.spec.name, "carlegid-staging-1", "someone-else"])
    assert ["ps", "-a", "--filter", f"label=carlegid.session={registry.instance}", "--format", "{{.Names}}"] in \
        fake.calls("ps")


def test_cleanup_with_the_feature_off_reads_the_marker(tmp_path, fake, registry):
    (tmp_path / "data" / "session_containers.json").write_text(json.dumps({"engine": str(fake.program)}))
    fake.add_container("carlegid-old-1", **{"carlegid.session": registry.instance})
    assert registry.cleanup_stale(None) == 1 and fake.running() == []
    assert not (tmp_path / "data" / "session_containers.json").exists()


def test_a_name_left_in_use_is_removed_and_started_again(tmp_path, fake, registry):
    spec_name = commands.container_name(registry.instance, manager_module._hash("chat-1", 10), False)
    fake.add_container(spec_name, **{"carlegid.session": "x"})
    container = registry.ensure(wanted(tmp_path, fake)).container
    assert container is not None and len(fake.calls("run")) == 2 and ["rm", "-f", spec_name] in fake.calls("rm")


def test_a_runtime_that_refuses_to_start_is_remembered_for_a_while(tmp_path, fake, registry):
    fake.change(fail_run="Error: cgroups are not available")
    first = registry.ensure(wanted(tmp_path, fake))
    second = registry.ensure(wanted(tmp_path, fake))
    assert first.reason == second.reason == manager_module.START_FAILED and "cgroups" in first.detail
    assert len(fake.calls("run")) == 1                       # not retried at every command


def test_rootful_docker_runs_as_the_user_and_gives_the_volume_to_the_user(tmp_path, monkeypatch, registry):
    fake = install(tmp_path, monkeypatch, name="docker", images=(IMAGE,))
    monkeypatch.setattr("engine.sandbox.core.container.engine_rootless", lambda engine: False)
    container = registry.ensure(wanted(tmp_path, fake)).container
    run, user = fake.calls("run"), f"{os.getuid()}:{os.getgid()}"
    assert run[0][:3] == ["run", "--rm", "--pull"] and run[0][-4:] == ["chown", IMAGE, user, "/var/cache/carlegid"]
    assert value_after(run[1], "--user") == [user] and "--userns" not in run[1]
    assert container.spec.user_mode == commands.USER_ID
    monkeypatch.setattr("engine.sandbox.core.container.engine_rootless", lambda engine: True)
    rootless = registry.ensure(wanted(tmp_path, fake, chat="chat-2")).container
    assert value_after(fake.calls("run")[-1], "--user") == ["0:0"] and rootless.spec.user_mode == "root-mapped"


# --------------------------------------------------------------------------- #
# The networked setup (setup_network: true, owner 2026-12-10)
# --------------------------------------------------------------------------- #

def test_sandbox_yaml_setup_network_is_a_flag_and_part_of_the_declaration(tmp_path):
    project = tmp_path / "app"
    (project / ".carlegid").mkdir(parents=True)
    (project / ".carlegid" / "sandbox.yaml").write_text("setup:\n  - pip install --user -e .\nsetup_network: true\n")
    online = declaration(project, IMAGE)
    assert online.setup_network and online.public()["setup_network"] is True
    assert online.digest() != Declaration(IMAGE, online.source, online.file, setup=online.setup).digest()
    (project / ".carlegid" / "sandbox.yaml").write_text("setup_network: yes please\n")
    assert "setup_network must be true or false" in declaration(project, IMAGE).error
    (project / ".carlegid" / "sandbox.yaml").write_text("setup_network: true\n")     # nothing to set up: no network
    assert declaration(project, IMAGE).setup_network is False


def test_the_networked_setup_runs_only_when_allowed_once_per_chat_in_a_short_container(tmp_path, fake, registry):
    declared = Declaration(IMAGE, "sandbox.yaml", setup=("echo online >> made.txt",), setup_network=True)
    refused = registry.ensure(wanted(tmp_path, fake, declared=declared))
    assert refused.container is None and refused.reason == manager_module.SETUP_FAILED
    assert refused.detail == manager_module.SETUP_NOT_ALLOWED and not (tmp_path / "project" / "made.txt").exists()
    asked = wanted(tmp_path, fake, chat="chat-2", declared=declared)
    assert registry.setup_pending(asked)
    allowed = registry.ensure(Wanted(**{**asked.__dict__, "setup_online": True}))
    assert allowed.container is not None and (tmp_path / "project" / "made.txt").read_text() == "online\n"
    short = [call for call in fake.calls("run") if "--rm" in call]
    assert len(short) == 1 and "--network" not in short[0] and short[0][-2:] == ["-c", "echo online >> made.txt"]
    assert value_after(short[0], "--name") == [allowed.container.spec.name + "-setup"]
    assert value_after(short[0], "-v")[0].startswith("carlegid-cache-")         # the session's cache volume
    long = [call for call in fake.calls("run") if "--rm" not in call]
    assert value_after(long[-1], "--network") == ["none"]                       # the session itself stays offline
    assert not registry.setup_pending(asked)
    twin = registry.ensure(wanted(tmp_path, fake, chat="chat-2", network=True, declared=declared))
    assert twin.container is not None and len([c for c in fake.calls("run") if "--rm" in c]) == 1   # not again
    assert (tmp_path / "project" / "made.txt").read_text() == "online\n"


def test_the_user_is_asked_once_and_nobody_to_ask_means_no(tmp_path, fake):
    import asyncio
    from types import SimpleNamespace

    from engine.sandbox.session import binding

    asked = []

    class Permissions:
        async def request(self, conversation_id, tool, arguments, summary, emit, **options):
            asked.append((tool, arguments["setup"], options.get("force_ask"), summary))
            return True

    declared = Declaration(IMAGE, "sandbox.yaml", setup=("uv sync",), setup_network=True)
    need = wanted(tmp_path, fake, chat="ask-1", declared=declared)
    context = SimpleNamespace(services=SimpleNamespace(permissions=Permissions()), interactive=True, restricted=False,
                              emit=None)
    binding._SETUP_ANSWERS.clear()
    try:
        assert asyncio.run(binding.setup_allowed(context, need)) is True
        assert asyncio.run(binding.setup_allowed(context, need)) is True and len(asked) == 1     # remembered
        assert asked[0][:3] == (binding.SETUP_PERMISSION_TOOL, ["uv sync"], True) and "uv sync" in asked[0][3]
        headless = SimpleNamespace(**{**vars(context), "interactive": False})
        other = wanted(tmp_path, fake, chat="ask-2", declared=declared)
        assert asyncio.run(binding.setup_allowed(headless, other)) is False and len(asked) == 1
    finally:
        binding._SETUP_ANSWERS.clear()
