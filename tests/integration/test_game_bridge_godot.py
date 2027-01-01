"""
The CarlEgid bridge for real (F070): Godot 4 runs the fixture game tests/fixtures/games/flag_runner headless on a
scratch copy, in bubblewrap, driven by a scripted policy end to end; the bridge itself refuses what is not declared,
a wrong token, a step past the caps; the same seed gives the same episode log; the game is killed at its time limit
and never left running. Skipped cleanly where Godot is not installed (bubblewrap missing: the sandboxed cases skip;
Xvfb missing: the frame case skips). A few seconds of CPU, no GPU (headless; frames use software OpenGL).
"""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from engine.core.settings.games import GamesSettings
from engine.integrations.games import game_sandbox, runner
from engine.integrations.games.client import BridgeError
from engine.integrations.games.playtest import PlaytestSpec, report_text, run_playtest
from engine.integrations.games.policies import ScriptedPolicy
from engine.integrations.games.project_copy import find_godot
from tests.support import network_guard

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "games" / "flag_runner"
GODOT = find_godot("")

pytestmark = pytest.mark.skipif(not GODOT, reason="Godot 4 is not installed")
needs_sandbox = pytest.mark.skipif(not GODOT or not game_sandbox.bubblewrap_usable(),
                                   reason="bubblewrap is not usable here")

CHECKS = [{"kind": "reach", "state": "reached_flag", "within_seconds": 60}, {"kind": "no_crash"},
          {"kind": "no_errors"}, {"kind": "min_fps", "fps": 30}, {"kind": "state_equals", "key": "jumps", "value": 1}]
RUN_JUMP_RUN = [[{"cmd": "press", "action": "move_right"}, {"cmd": "step", "frames": 60}],
                [{"cmd": "hold", "action": "jump", "frames": 1}, {"cmd": "step", "frames": 120}],
                [{"cmd": "step", "frames": 60}]]


def _games(**values) -> GamesSettings:
    return GamesSettings(godot_bridge=True, **values)


def _still_running(folder: Path) -> str:
    done = subprocess.run(["pgrep", "-af", str(folder)], capture_output=True, text=True)
    return done.stdout.strip()


def _allow_bridge_port(monkeypatch) -> None:
    """The suite's network guard lets a test reach only the loopback ports it allows: the bridge's, once printed."""
    real = runner.open_tcp

    async def open_allowed(port: int, *args):
        network_guard.allow_port(port)
        return await real(port, *args)

    monkeypatch.setattr(runner, "open_tcp", open_allowed)


async def _playtest(tmp_path: Path, seed: int = 7, script=RUN_JUMP_RUN, checks=CHECKS, **games) -> dict:
    spec = PlaytestSpec(project=str(FIXTURE), goal="reach the flag", checks=checks, seed=seed,
                        observe_frame=games.get("frames", False))
    return await run_playtest(spec, ScriptedPolicy(script), _games(**games), runs_dir=tmp_path / "runs")


# --------------------------------------------------------------------------------------------------------------- #
# End to end
# --------------------------------------------------------------------------------------------------------------- #

@needs_sandbox
@pytest.mark.asyncio
async def test_a_scripted_playtest_reaches_the_flag_in_the_sandbox(tmp_path):
    report = await _playtest(tmp_path)
    assert report["passed"], report_text(report)
    assert report["stop_reason"] == "goal reached" and report["sandbox"] == "bubblewrap"
    assert report["exit_code"] == 0 and not report["killed"] and report["refused"] == 0
    assert report["frames"] == 181 and report["game_seconds"] == pytest.approx(3.017, abs=0.001)
    assert report["godot"].startswith("4.") and report["last_state"]["reached_flag"] is True
    assert "secret" not in report["last_state"]                      # published, not declared: never sent
    assert any("'script': not readable" in reason for reason in report["whitelist_refusals"])
    folder = Path(report["folder"])
    assert (folder / "report.json").is_file() and (folder / "episode.jsonl").is_file()
    assert not (folder / "project").exists() and not _still_running(folder)
    lines = [json.loads(line) for line in (folder / "episode.jsonl").read_text(encoding="utf-8").splitlines()]
    assert lines[0]["episode"]["seed"] == 7 and lines[-1]["outcome"]["stop_reason"] == "goal reached"
    assert lines[3]["observation"]["nodes"]["Player"]["position"] == [280.0, 0.0]     # 60 frames at 240 units/s


@needs_sandbox
@pytest.mark.asyncio
async def test_the_same_seed_gives_the_same_episode(tmp_path):
    first, second = await _playtest(tmp_path, seed=11), await _playtest(tmp_path, seed=11)
    other = await _playtest(tmp_path, seed=12)
    assert first["log_digest"] == second["log_digest"]
    assert first["last_state"]["wind"] == second["last_state"]["wind"] != other["last_state"]["wind"]
    assert first["log_digest"] != other["log_digest"]


@pytest.mark.asyncio
async def test_without_bubblewrap_the_loopback_bridge_with_the_token(tmp_path, monkeypatch):
    monkeypatch.setattr(game_sandbox, "bubblewrap_usable", lambda: False)
    _allow_bridge_port(monkeypatch)
    refused = await _playtest(tmp_path)
    assert refused.get("refused_run") and "only in the sandbox" in refused["stop_reason"]
    report = await _playtest(tmp_path, allow_unsandboxed=True)
    assert report["passed"], report_text(report)
    assert report["sandbox"] == "none (limits only)" and not _still_running(Path(report["folder"]))


@pytest.mark.skipif(not shutil.which("xvfb-run"), reason="Xvfb is not installed")
@pytest.mark.asyncio
async def test_frames_come_from_a_private_virtual_display(tmp_path, monkeypatch):
    _allow_bridge_port(monkeypatch)                                  # used only where bubblewrap is missing
    report = await _playtest(tmp_path, frames=True, allow_unsandboxed=True,
                             checks=[{"kind": "reach", "state": "reached_flag"}, {"kind": "no_crash"}])
    assert report["passed"], report_text(report)
    lines = [json.loads(line) for line in Path(report["log"]).read_text(encoding="utf-8").splitlines()]
    frames = [line["observation"]["frame_sha256"] for line in lines if "frame_sha256" in line.get("observation", {})]
    assert len(frames) >= 3 and len(set(frames)) >= 2               # the picture changes as the runner moves


# --------------------------------------------------------------------------------------------------------------- #
# The bridge's own refusals and the caps
# --------------------------------------------------------------------------------------------------------------- #

def _options(**values) -> runner.RunOptions:
    return runner.RunOptions.from_settings(_games(allow_unsandboxed=True), GODOT, **values)


@pytest.mark.asyncio
async def test_the_bridge_refuses_what_the_game_does_not_declare(tmp_path):
    async with runner.GameSession(FIXTURE, tmp_path / "run", _options()) as game:
        assert (await game.call("press", action="debug_teleport"))["error"] == "action not allowed: debug_teleport"
        too_long = await game.call("step", frames=301)                   # the game tightened max_step_frames to 300
        assert not too_long["ok"] and "1..300" in too_long["error"]
        observation = (await game.call("observe", tree=True))["observation"]
        assert set(observation["nodes"]) == {"Player", "Flag"} and "script" not in observation["nodes"]["Player"]
        assert "secret" not in observation["state"] and observation["paused"] is True
        assert {row["path"] for row in observation["tree"]} >= {".", "Player", "Player/Camera", "Wall", "Flag"}
        for _ in range(12):
            assert (await game.call("step", frames=300))["ok"]
        capped = await game.call("step", frames=1)                       # max_episode_frames 3600 reached
        assert not capped["ok"] and capped["error"] == "episode frame limit reached"
        reset = await game.call("reset")
        assert reset["observation"]["frame"] == 0 and reset["observation"]["episode_frame"] == 3600
    assert game.end.exit_code == 0 and not game.end.errors and not _still_running(tmp_path / "run")


@pytest.mark.asyncio
async def test_a_wrong_token_is_refused_and_the_game_ended(tmp_path, monkeypatch):
    real = game_sandbox.game_environment

    def wrong_token(copy, **values):
        return {**real(copy, **values), "CARLEGID_BRIDGE_TOKEN": "f" * 32}

    monkeypatch.setattr(game_sandbox, "game_environment", wrong_token)
    with pytest.raises(BridgeError, match="refused the hello"):
        async with runner.GameSession(FIXTURE, tmp_path / "run", _options()):
            pass
    assert not _still_running(tmp_path / "run")


@pytest.mark.asyncio
async def test_the_game_is_killed_at_its_time_limit(tmp_path):
    class SlowPolicy:
        name = "slow"

        async def decide(self, observation, info):
            await asyncio.sleep(4)
            return [{"cmd": "step", "frames": 1}]

    spec = PlaytestSpec(project=str(FIXTURE), goal="reach the flag", checks=[{"kind": "no_crash"}])
    report = await run_playtest(spec, SlowPolicy(), _games(allow_unsandboxed=True, max_seconds=2),
                                runs_dir=tmp_path / "runs")
    assert report["stop_reason"].startswith("the bridge stopped") and report["timed_out"] and report["killed"]
    assert report["passed"] is False and not _still_running(Path(report["folder"]))


@pytest.mark.asyncio
async def test_a_project_never_imported_gets_its_first_import_in_the_copy(tmp_path):
    project = tmp_path / "game"
    shutil.copytree(FIXTURE, project)
    (project / "icon.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" width="8" height="8">'
                                      '<rect width="8" height="8" fill="red"/></svg>', encoding="utf-8")
    subprocess.run([GODOT, "--headless", "--path", str(project), "--import"], capture_output=True, timeout=120,
                   env={"HOME": str(tmp_path / "home"), "PATH": "/usr/bin:/bin"})
    assert (project / "icon.svg.import").is_file()
    shutil.rmtree(project / ".godot")                                # as a project fresh from its repository
    async with runner.GameSession(project, tmp_path / "run", _options(keep_copy=True)) as game:
        assert (game.copy / ".godot" / "imported").is_dir()
        assert (await game.call("observe"))["ok"]
    assert not (project / ".godot").exists()                         # the original is never written
