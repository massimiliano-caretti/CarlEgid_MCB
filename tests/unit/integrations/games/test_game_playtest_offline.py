"""
The play-test loop without Godot (F070, engine/integrations/games/playtest.py, checks.py, policies.py, episode.py,
tool_draft.py): a fake game session, scripted and model policies, the checks, the deterministic log, the switch, and
the draft tool that is NOT registered.
"""

from __future__ import annotations

import json

import pytest

from engine.core.settings.games import GamesSettings
from engine.integrations.games import playtest, policies, protocol, tool_draft
from engine.integrations.games.checks import CheckTracker, parse_checks
from engine.integrations.games.client import RequestRefused
from engine.integrations.games.episode import EpisodeLog, stable_observation
from engine.integrations.games.whitelist import Whitelist


class FakeSession:
    """A game where move_right moves the player 4 units a frame; the flag is at x >= 100."""

    def __init__(self):
        self.whitelist = Whitelist(actions=("move_right", "jump"))
        self.sent: list[tuple[str, dict]] = []
        self.frame, self.x, self.held, self.max_frames = 0, 0.0, {}, 100

    def alive(self) -> bool:
        return True

    async def call(self, cmd: str, **fields) -> dict:
        try:
            protocol.request(cmd, 1, **fields)                  # what the real client checks before sending
        except protocol.ProtocolError as exc:
            raise RequestRefused(str(exc)) from None
        self.sent.append((cmd, fields))
        if cmd == "press":
            self.held[fields["action"]] = 1.0
        elif cmd == "release":
            self.held.pop(fields["action"], None)
        elif cmd in ("step", "hold"):
            if self.frame + fields["frames"] > self.max_frames:
                return {"ok": False, "error": "episode frame limit reached"}
            for _ in range(fields["frames"]):
                self.frame += 1
                self.x += 4.0 if "move_right" in self.held else 0.0
            return {"ok": True, "step_usec": 1000 * fields["frames"], "observation": self.observation()}
        return {"ok": True, "observation": self.observation()} if cmd == "observe" else {"ok": True}

    def observation(self) -> dict:
        return {"frame": self.frame, "held": dict(self.held), "state": {"reached_flag": self.x >= 100},
                "nodes": {"Player": {"position": [self.x, 0.0]}}}


def _episode(checks, **spec):
    session = FakeSession()
    parsed, problems = parse_checks(checks)
    assert not problems
    episode = playtest._Episode(session, EpisodeLog({"seed": 1}), CheckTracker(parsed, 60),
                                playtest.PlaytestSpec(project="x", **spec))
    return session, episode


# --------------------------------------------------------------------------------------------------------------- #
# The loop
# --------------------------------------------------------------------------------------------------------------- #

@pytest.mark.asyncio
async def test_refused_commands_are_never_sent_and_a_decision_always_moves_time():
    session, episode = _episode([{"kind": "reach", "state": "reached_flag"}], frames_per_decision=5)
    await episode.decision([{"cmd": "quit"}, {"cmd": "hello", "token": "x"}, {"cmd": "press", "action": "teleport"},
                            {"cmd": "press", "action": "jump", "code": "OS.execute"}, "not a command",
                            {"cmd": "press", "action": "move_right"}])
    assert [cmd for cmd, _ in session.sent] == ["press", "step"]            # the auto step of a step-less decision
    assert session.sent[1][1]["frames"] == 5 and episode.refused == 5
    refusals = [line["error"] for line in episode.log.lines[1:] if not line["ok"]]
    assert all(reason.startswith("refused before sending") for reason in refusals) and len(refusals) == 5


@pytest.mark.asyncio
async def test_the_episode_stops_when_the_goal_holds():
    session, episode = _episode([{"kind": "reach", "state": "reached_flag", "within_seconds": 1}])
    policy = policies.ScriptedPolicy([[{"cmd": "press", "action": "move_right"}, {"cmd": "step", "frames": 30},
                                       {"cmd": "step", "frames": 30}], [{"cmd": "step", "frames": 300}]])
    reason = await playtest._play(episode, policy, episode.spec, {"physics_fps": 60})
    assert reason == "goal reached" and session.frame == 30                 # the second step was never sent
    rows = episode.tracker.results(crashed=False, errors=[], sim_fps=1000.0)
    assert rows[0]["passed"] and "0.5 s" in rows[0]["detail"]


@pytest.mark.asyncio
async def test_a_finished_policy_ends_the_episode():
    _, episode = _episode([{"kind": "reach", "state": "reached_flag"}])
    reason = await playtest._play(episode, policies.ScriptedPolicy([[{"cmd": "step", "frames": 2}]]), episode.spec,
                                  {})
    assert reason == "the policy finished"


@pytest.mark.asyncio
async def test_the_frame_limit_ends_the_episode_and_a_failing_policy_cuts_it():
    session, episode = _episode([{"kind": "reach", "state": "reached_flag"}])
    policy = policies.ScriptedPolicy([[{"cmd": "step", "frames": 60}]] * 5)
    assert await playtest._play(episode, policy, episode.spec, {}) == "episode frame limit reached"
    assert session.frame == 60 and policy.position == 2

    class Broken:
        name = "broken"

        async def decide(self, observation, info):
            raise ConnectionError("Ollama is not running")

    _, episode = _episode([{"kind": "no_crash"}])
    with pytest.raises(playtest.PolicyFailed, match="Ollama is not running"):
        await playtest._play(episode, Broken(), episode.spec, {})


@pytest.mark.asyncio
async def test_the_switch_and_the_checks_are_enforced_first(tmp_path):
    with pytest.raises(playtest.GamesOff):
        await playtest.run_playtest(playtest.PlaytestSpec(project="x"), policies.ScriptedPolicy([]),
                                    GamesSettings(), runs_dir=tmp_path)
    with pytest.raises(ValueError, match="unknown check kind"):
        await playtest.run_playtest(playtest.PlaytestSpec(project="x", checks=[{"kind": "fun"}]),
                                    policies.ScriptedPolicy([]), GamesSettings(godot_bridge=True), runs_dir=tmp_path)
    assert playtest.availability(GamesSettings()) == "games.godot_bridge is off"
    assert "not installed" in playtest.availability(GamesSettings(godot_bridge=True, godot_path=str(tmp_path / "no")))
    assert playtest.runs_folder(GamesSettings(), tmp_path) == tmp_path / "games" / "runs"
    assert list(tmp_path.iterdir()) == []


# --------------------------------------------------------------------------------------------------------------- #
# Checks
# --------------------------------------------------------------------------------------------------------------- #

def test_check_specs_are_validated():
    _, problems = parse_checks([{"kind": "reach"}, {"kind": "reach", "state": "a", "node": "b"},
                                {"kind": "reach", "node": "P", "target": [1]}, {"kind": "min_fps", "fps": 0},
                                {"kind": "state_equals"}, {"kind": "reach", "state": "a", "within_seconds": -1}, 3])
    assert len(problems) == 7
    checks, problems = parse_checks([{"kind": "no_crash"}] * 20)
    assert len(checks) == 16 and "at most 16" in problems[0]


def test_every_check_kind_is_judged_on_facts():
    checks, _ = parse_checks([
        {"kind": "reach", "node": "Player", "target": [100, 0], "distance": 5, "within_seconds": 1},
        {"kind": "no_crash"}, {"kind": "no_errors"}, {"kind": "min_fps", "fps": 30},
        {"kind": "state_equals", "key": "jumps", "value": 1}])
    tracker = CheckTracker(checks, 60)
    tracker.observe({"frame": 90, "nodes": {"Player": {"position": [97.0, 0.0]}}, "state": {"jumps": 1}})
    rows = tracker.results(crashed=True, errors=["SCRIPT ERROR: x"], sim_fps=12.0)
    assert [row["passed"] for row in rows] == [False, False, False, False, True]   # reached at 1.5 s > 1 s
    assert "1.5" in rows[0]["detail"] and "SCRIPT ERROR" in rows[2]["detail"]
    assert tracker.goal_reached()
    assert not CheckTracker([], 60).goal_reached()


# --------------------------------------------------------------------------------------------------------------- #
# The model policy
# --------------------------------------------------------------------------------------------------------------- #

@pytest.mark.asyncio
async def test_the_model_chooses_only_among_the_declared_actions():
    asked = []

    async def ask(messages, schema):
        asked.append((messages, schema))
        return json.dumps({"press": ["move_right", "fly"], "tap": ["jump"], "frames": 999})

    policy = policies.ModelPolicy(ask, "reach the flag", ["move_right", "jump"], frames_per_decision=10,
                                  max_decisions=1)
    observation = {"frame": 3, "held": {"jump": 1.0}, "state": {"reached_flag": False},
                   "nodes": {"Player": {"position": [1.0, 2.0]}, "Gone": None}, "frame_png": "AAAA"}
    commands = await policy.decide(observation, {"physics_fps": 60})
    schema = asked[0][1]
    assert schema["properties"]["press"]["items"]["enum"] == ["move_right", "jump"]
    assert schema["properties"]["frames"]["maximum"] == 10
    prompt = asked[0][0][1]["content"]
    assert "reached_flag=false" in prompt and "Player: position=[1.0, 2.0]" in prompt and "AAAA" not in prompt
    assert commands == [{"cmd": "release", "action": "jump"}, {"cmd": "press", "action": "move_right"},
                        {"cmd": "hold", "action": "jump", "frames": 1}, {"cmd": "step", "frames": 9}]
    assert await policy.decide(observation, {}) is None                     # max_decisions reached


@pytest.mark.asyncio
async def test_an_unreadable_answer_keeps_holding_and_steps():
    async def ask(messages, schema):
        return "I think you should jump!"

    policy = policies.ModelPolicy(ask, "goal", ["move_right"], frames_per_decision=8)
    commands = await policy.decide({"held": {"move_right": 1.0}}, {})
    assert commands == [{"cmd": "step", "frames": 8}] and policy.unreadable == 1


@pytest.mark.asyncio
async def test_ollama_ask_constrains_the_answer_to_the_schema():
    class Client:
        async def chat(self, model, messages, think=None, format=None):
            self.call = (model, think, format)
            return {"content": '{"press": [], "tap": [], "frames": 1}'}

    client = Client()
    ask = policies.ollama_ask(client, "qwen3.5:9b")
    assert json.loads(await ask([{"role": "user", "content": "x"}], {"type": "object"}))["frames"] == 1
    assert client.call == ("qwen3.5:9b", False, {"type": "object"})


# --------------------------------------------------------------------------------------------------------------- #
# The episode log and the draft tool
# --------------------------------------------------------------------------------------------------------------- #

def test_the_episode_log_is_deterministic_and_keeps_no_frame_bytes(tmp_path):
    def build():
        log = EpisodeLog({"seed": 3, "game": "g"})
        log.command("step", {"frames": 2}, {"ok": True, "step_usec": 123, "observation": {"frame": 2,
                                                                                          "frame_png": "QUJD"}})
        log.command("press", {"action": "x"}, {"ok": False, "error": "action not allowed: x"})
        log.finish({"stop_reason": "done"})
        return log

    first, second = build(), build()
    assert first.text() == second.text() and first.digest() == second.digest()
    assert "step_usec" not in first.text() and "QUJD" not in first.text()
    assert stable_observation({"frame_png": "QUJD"})["frame_sha256"]
    path = first.write(tmp_path / "logs" / "episode.jsonl")
    lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert lines[0] == {"episode": {"seed": 3, "game": "g"}} and lines[2]["error"] == "action not allowed: x"


def test_the_draft_tool_is_measured_and_not_registered():
    from engine.tools.framework.registry import default_tools

    assert tool_draft.schema_tokens() == 311
    assert tool_draft.NAME not in {tool.name for tool in default_tools()}
    baseline = (playtest.Path(__file__).resolve().parents[4] / "tests" / "support" / "schema_tokens_baseline.json")
    assert tool_draft.NAME not in json.loads(baseline.read_text(encoding="utf-8"))["tools"]
