"""
The play-test runner without Godot (F070, engine/integrations/games/project_copy.py, game_sandbox.py, client.py,
runner.py): the scratch copy, the sandboxed command line and its empty environment, the client over fake streams, and
every refusal before anything starts.
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

import pytest

from engine.integrations.games import game_sandbox, project_copy, runner
from engine.integrations.games.client import BridgeClient, BridgeError, RequestRefused
from engine.integrations.games.protocol import PREFIX, Limits

FIXTURE = Path(__file__).resolve().parents[3] / "fixtures" / "games" / "flag_runner"


# --------------------------------------------------------------------------------------------------------------- #
# The scratch copy
# --------------------------------------------------------------------------------------------------------------- #

def test_the_copy_gets_our_addon_first_and_never_touches_the_original(tmp_path):
    project = tmp_path / "game"
    project.mkdir()
    (project / "project.godot").write_text(
        'config_version=5\n\n[application]\nconfig/name="x"\nrun/flush_stdout_on_print=false\n\n'
        '[autoload]\n\nGame="*res://game.gd"\nCarlEgidBridge="*res://addons/carlegid_bridge/old.gd"\n',
        encoding="utf-8")
    (project / "addons" / "carlegid_bridge").mkdir(parents=True)
    (project / "addons" / "carlegid_bridge" / "bridge.gd").write_text("# an old or altered copy", encoding="utf-8")
    (project / ".git").mkdir()
    (project / "outside").symlink_to(Path.home())
    before = (project / "project.godot").read_text(encoding="utf-8")
    copy = project_copy.prepare(project, tmp_path / "run" / "project", {"actions": ["jump"]})
    text = (copy / "project.godot").read_text(encoding="utf-8")
    autoloads = [line for line in text.split("[autoload]", 1)[1].splitlines() if line.strip()]
    assert autoloads[0] == project_copy.AUTOLOAD_LINE and autoloads[1] == 'Game="*res://game.gd"'
    assert text.count("CarlEgidBridge=") == 1 and text.count("run/flush_stdout_on_print=true") == 1
    assert "flush_stdout_on_print=false" not in text
    ours = (project_copy.ADDON / "bridge.gd").read_text(encoding="utf-8")
    assert (copy / "addons" / "carlegid_bridge" / "bridge.gd").read_text(encoding="utf-8") == ours
    assert json.loads((copy / "carlegid_bridge.json").read_text(encoding="utf-8")) == {"actions": ["jump"]}
    assert not (copy / ".git").exists() and not (copy / "outside").exists()     # no VCS, no link followed
    assert (project / "project.godot").read_text(encoding="utf-8") == before
    assert project_copy.patch_project_godot(text) == text                        # idempotent
    with pytest.raises(ValueError):
        project_copy.prepare(tmp_path / "nothing", tmp_path / "other")


def test_project_facts(tmp_path):
    assert project_copy.physics_fps("[physics]\ncommon/physics_ticks_per_second=120\n") == 120
    assert project_copy.physics_fps("[physics]\ncommon/physics_ticks_per_second=x\n") == 60
    assert project_copy.physics_fps("") == 60
    (tmp_path / "icon.png.import").write_text("[remap]\n", encoding="utf-8")
    assert project_copy.needs_import(tmp_path)
    (tmp_path / ".godot" / "imported").mkdir(parents=True)
    assert not project_copy.needs_import(tmp_path)
    assert project_copy.project_size(FIXTURE) > 0
    assert project_copy.find_godot(str(tmp_path / "missing")) == ""


# --------------------------------------------------------------------------------------------------------------- #
# The command line and the environment
# --------------------------------------------------------------------------------------------------------------- #

def test_the_sandboxed_command_hides_home_and_network_and_writes_only_the_copy(tmp_path, monkeypatch):
    monkeypatch.setattr(game_sandbox.shutil, "which", lambda name: f"/usr/bin/{name}")
    godot = tmp_path / "opt" / "godot" / "Godot"
    godot.parent.mkdir(parents=True)
    godot.write_text("")
    copy = tmp_path / "run" / "project"
    copy.mkdir(parents=True)
    command = game_sandbox.game_command(str(godot), copy, fps=60, frames=False, sandboxed=True, cpu_seconds=40)
    assert command[0] == "/usr/bin/bwrap" and "--unshare-all" in command and "--die-with-parent" in command
    binds = [command[i + 1] for i, part in enumerate(command) if part == "--bind"]
    assert binds == [os.path.realpath(copy)]                                    # the only writable place
    assert ["--ro-bind", os.path.realpath(godot.parent)] == command[command.index("--ro-bind", 3):][:2]
    assert ["--tmpfs", os.path.realpath(Path.home())] in [command[i:i + 2] for i in range(len(command))]
    assert "--share-net" not in command and "--headless" in command and "xvfb-run" not in " ".join(command)
    assert command[command.index("--fixed-fps") + 1] == "60" and "--cpu=40" in " ".join(command)
    framed = game_sandbox.game_command(str(godot), copy, fps=30, frames=True, sandboxed=True, cpu_seconds=40)
    assert "/usr/bin/xvfb-run" in framed and "opengl3" in framed and "--headless" not in framed
    assert framed[framed.index("--dir") + 1] == "/tmp/.X11-unix"
    plain = game_sandbox.game_command(str(godot), copy, fps=60, frames=False, sandboxed=False, cpu_seconds=40)
    assert "/usr/bin/bwrap" not in plain


def test_the_environment_is_built_from_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setenv("GITHUB_TOKEN", "secret")
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/run/user/1000/bus")
    env = game_sandbox.game_environment(tmp_path, token="t" * 32, seed=5, limits=Limits(), frames=False,
                                        transport="stdio")
    assert "DISPLAY" not in env and "GITHUB_TOKEN" not in env and "DBUS_SESSION_BUS_ADDRESS" not in env
    assert env["HOME"].startswith(str(tmp_path)) and env["CARLEGID_BRIDGE_SEED"] == "5"
    assert json.loads(env["CARLEGID_BRIDGE_LIMITS"])["max_step_frames"] == 600
    framed = game_sandbox.game_environment(tmp_path, token="t" * 32, seed=5, limits=Limits(), frames=True,
                                           transport="tcp")
    assert framed["LIBGL_ALWAYS_SOFTWARE"] == "1" and framed["CARLEGID_BRIDGE_FRAMES"] == "1"


# --------------------------------------------------------------------------------------------------------------- #
# The client over fake streams
# --------------------------------------------------------------------------------------------------------------- #

class FakeWriter:
    def __init__(self, reader: asyncio.StreamReader, answers):
        self.reader, self.answers, self.sent = reader, answers, []

    def write(self, data: bytes) -> None:
        message = json.loads(data)
        self.sent.append(message)
        for line in self.answers(message):
            self.reader.feed_data(line.encode() + b"\n")

    async def drain(self) -> None:
        return None


def _client(answers, **limits):
    reader = asyncio.StreamReader()
    writer = FakeWriter(reader, answers)
    return BridgeClient(reader, writer, prefixed=True, limits=Limits(**limits), answer_timeout_s=0.5), writer


@pytest.mark.asyncio
async def test_the_client_skips_the_games_output_and_matches_ids():
    def answers(message):
        return ["the game prints this", PREFIX + json.dumps({"id": 999, "ok": True}),
                PREFIX + json.dumps({"id": message["id"], "ok": True, "info": {"protocol": 1}})]

    client, writer = _client(answers)
    assert await client.hello("x" * 32) == {"protocol": 1}
    assert list(client.output) == ["the game prints this"] and client.commands == 1
    with pytest.raises(RequestRefused):
        await client.call("eval", code="1")
    assert len(writer.sent) == 1                                        # nothing outside the protocol was sent


@pytest.mark.asyncio
async def test_the_client_reports_a_silent_or_closed_bridge():
    client, _ = _client(lambda message: [])
    with pytest.raises(BridgeError, match="no answer"):
        await client.call("observe")
    reader = asyncio.StreamReader()
    reader.feed_eof()
    closed = BridgeClient(reader, FakeWriter(reader, lambda m: []), prefixed=True, limits=Limits())
    with pytest.raises(BridgeError, match="closed"):
        await closed.call("observe")
    refused = _client(lambda m: [PREFIX + json.dumps({"id": m["id"], "ok": False, "error": "no"})])[0]
    with pytest.raises(BridgeError, match="refused the hello"):
        await refused.hello("x" * 32)


@pytest.mark.asyncio
async def test_the_client_paces_commands_to_the_rate_cap(monkeypatch):
    slept = []

    async def sleep(seconds):
        slept.append(seconds)

    client, _ = _client(lambda m: [PREFIX + json.dumps({"id": m["id"], "ok": True})], max_commands_per_second=3)
    monkeypatch.setattr("engine.integrations.games.client.asyncio.sleep", sleep)
    for _ in range(4):
        await client.call("observe")
    assert len(slept) == 1 and 0 < slept[0] <= 1.0


# --------------------------------------------------------------------------------------------------------------- #
# Refusals before anything starts
# --------------------------------------------------------------------------------------------------------------- #

def _session(tmp_path, project=FIXTURE, **options):
    return runner.GameSession(project, tmp_path / "run", runner.RunOptions(godot=options.pop("godot", "/bin/true"),
                                                                           **options))


def test_a_run_is_refused_without_godot_project_sandbox_or_room(tmp_path, monkeypatch):
    monkeypatch.setattr(game_sandbox, "bubblewrap_usable", lambda: True)
    with pytest.raises(runner.GameRefused, match="Godot 4 is not installed"):
        _session(tmp_path, godot="").check()
    with pytest.raises(runner.GameRefused, match="not a Godot project"):
        _session(tmp_path, project=tmp_path).check()
    with pytest.raises(runner.GameRefused, match="larger than"):
        _session(tmp_path, max_project_bytes=10).check()
    monkeypatch.setattr(game_sandbox, "bubblewrap_usable", lambda: False)
    with pytest.raises(runner.GameRefused, match="only in the sandbox"):
        _session(tmp_path).check()
    session = _session(tmp_path, allow_unsandboxed=True)
    session.check()
    assert session.sandboxed is False
    assert not (tmp_path / "run").exists()                              # nothing copied by the checks


@pytest.mark.asyncio
async def test_a_game_without_declaration_is_never_started(tmp_path, monkeypatch):
    monkeypatch.setattr(game_sandbox, "bubblewrap_usable", lambda: True)
    project = tmp_path / "game"
    project.mkdir()
    (project / "project.godot").write_text("[application]\n", encoding="utf-8")
    started = []

    async def start(*args, **kwargs):
        started.append(args)
        raise AssertionError("never started")

    monkeypatch.setattr("engine.core.platform.spawn.start", start)
    with pytest.raises(runner.GameRefused, match="declares no carlegid_bridge.json"):
        async with _session(tmp_path, project=project):
            pass
    assert started == [] and not (tmp_path / "run" / "project").exists()    # the copy removed at the end


def test_options_from_settings():
    from engine.core.settings.games import GamesSettings

    games = GamesSettings(max_seconds=5, max_commands=7, max_step_frames=30, frames=True, max_project_mb=1)
    options = runner.RunOptions.from_settings(games, "/usr/bin/godot", seed=3)
    assert (options.max_seconds, options.max_commands, options.limits.max_step_frames, options.frames,
            options.seed, options.max_project_bytes) == (5.0, 7, 30, True, 3, 1024 * 1024)
    assert runner.GameEnd(exit_code=-9, stopped_by_itself=True).crashed
    assert not runner.GameEnd(exit_code=0, stopped_by_itself=True).crashed
    assert not runner.GameEnd(exit_code=-9, killed=True).crashed
