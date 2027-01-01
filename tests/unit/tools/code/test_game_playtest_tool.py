"""game_playtest, the chat's way to the Godot bridge (engine/tools/code/game_playtest.py): registered only while
games.godot_bridge is on, offered only for a request about Godot, never run on a folder that is not a project. The
play itself is replaced here (tests/unit/integrations/games, tests/integration/test_game_bridge_godot.py)."""

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.core.settings.games import GamesSettings
from engine.integrations.games import playtest
from engine.tools.code.game_playtest import NAME, GamePlaytestTool, register_game_tool
from engine.tools.framework.registry import ToolRegistry, default_tools
from tests.unit.agents.tool_choice.test_displacement import _names

GAME = Path(__file__).resolve().parents[3] / "fixtures" / "games" / "flag_runner"


def _context(on=True, root=GAME.parent):
    async def status(text):
        return None
    settings = SimpleNamespace(games=GamesSettings(godot_bridge=on), paths=SimpleNamespace(data_dir=root))
    return SimpleNamespace(services=SimpleNamespace(settings=settings, ollama=object()), model_name="m", status=status,
                           project_root=root, code_root=root, workspace=root)


@pytest.fixture
def played(monkeypatch):
    seen = []

    async def run(spec, policy, games, *, runs_dir):
        seen.append((spec, policy))
        return {"passed": True, "goal": spec.goal, "stop_reason": "goal reached", "checks": []}
    monkeypatch.setattr(playtest, "run_playtest", run)
    monkeypatch.setattr(playtest, "find_godot", lambda configured="": "/usr/bin/godot")
    return seen


def _run(arguments, context=None):
    return asyncio.run(GamePlaytestTool().run(arguments, context or _context()))


def test_the_model_plays_among_the_declared_actions(played):
    result = _run({"project": "flag_runner", "goal": "reach the flag", "checks": [{"kind": "no_crash"}], "seed": 3})
    assert result.ok and "PASSED" in result.output
    spec, policy = played[0]
    assert (spec.project, spec.seed, spec.checks) == (str(GAME), 3, [{"kind": "no_crash"}])
    assert policy.name == "model" and "jump" in policy.actions


def test_a_script_is_played_as_given(played):
    script = [[{"cmd": "press", "action": "move_right"}, {"cmd": "step", "frames": 30}]]
    assert _run({"project": str(GAME / "project.godot"), "goal": "g", "script": script}).ok
    assert played[0][1].name == "scripted" and played[0][1].decisions == script


def test_what_cannot_be_played_says_why(played, tmp_path):
    (tmp_path / "bare").mkdir()
    (tmp_path / "bare" / "project.godot").write_text("[application]\n", encoding="utf-8")
    for arguments, context, words in (
            ({"project": str(tmp_path), "goal": "g"}, None, "no project.godot"),
            ({"goal": "g"}, None, "no project.godot"),
            ({"project": str(tmp_path / "bare"), "goal": "g"}, None, "declares no"),
            ({"project": "flag_runner", "goal": "g", "policy": "scripted"}, None, "needs a script"),
            ({"project": "flag_runner", "goal": "g"}, _context(on=False), "godot_bridge is off")):
        result = _run(arguments, context)
        assert not result.ok and words in result.output, (arguments, result.output)
    assert played == []


def test_registered_only_with_the_bridge_and_offered_only_for_godot():
    assert NAME not in {tool.name for tool in default_tools()}
    for on in (False, True):
        services = SimpleNamespace(settings=SimpleNamespace(games=GamesSettings(godot_bridge=on)), tools=ToolRegistry([]))
        assert register_game_tool(services) is on and (services.tools.get(NAME) is not None) is on
    assert NAME in _names("prova il mio gioco in godot") and NAME not in _names("prova il mio gioco in unity")
    assert NAME not in _names("prova il mio gioco in godot", missing=(NAME,))
