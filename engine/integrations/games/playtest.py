"""
A play-test: a goal, a policy and checks, run on a real game through the bridge, ending in a report and a
deterministic episode log. The entry the agents use (the future game_playtest tool calls run_playtest).

    spec = PlaytestSpec(project="~/games/runner", goal="reach the flag",
                        checks=[{"kind": "reach", "state": "reached_flag", "within_seconds": 60},
                                {"kind": "no_crash"}, {"kind": "min_fps", "fps": 30}])
    report = await run_playtest(spec, ScriptedPolicy([...]) or ModelPolicy(...), settings.games, runs_dir=...)

Every policy command is checked here before it is sent (a protocol command a policy may use, an action the game
declares); a refused one is logged and counted, never sent. The episode stops when every reach check holds, when the
policy is done, or at a cap (decisions, commands, frames, wall-clock seconds); the game is killed at the end in
every case; an episode cut short (time limit, the game gone, the policy's model call failed) never passes.
Nothing here runs while games.godot_bridge is off.

    availability(games) -> ""  or the reason a play-test cannot run here
    runs_folder(games, data_dir)  where the runs' folders go
    run_playtest(spec, policy, games, runs_dir) -> report (dict; also report.json and episode.jsonl in its folder)
    report_text(report) -> str  the report in a few lines (what the model reads)
"""

from __future__ import annotations

import asyncio
import json
import secrets
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from engine.integrations.games.checks import CheckTracker, parse_checks
from engine.integrations.games.client import BridgeError, RequestRefused
from engine.integrations.games.episode import EpisodeLog, project_digest
from engine.integrations.games.policies import POLICY_COMMANDS, Policy
from engine.integrations.games.project_copy import find_godot
from engine.integrations.games.protocol import ACTION_COMMANDS, PROTOCOL
from engine.integrations.games.runner import GameRefused, GameSession, RunOptions

MAX_COMMANDS_PER_DECISION = 32
FRAME_LIMIT = "episode frame limit reached"      # the bridge's answer to a step past max_episode_frames


class GamesOff(RuntimeError):
    """games.godot_bridge is off: no play-test runs."""


class PolicyFailed(RuntimeError):
    """The policy could not decide (its model call failed): the episode is cut short, the report still written."""


@dataclass
class PlaytestSpec:
    project: str
    goal: str = ""
    checks: list[dict] = field(default_factory=list)
    seed: int = 0
    declaration: dict | None = None          # the owner's declaration for a game that has none
    frames_per_decision: int = 15            # a decision without a step runs this many frames
    max_decisions: int = 200
    observe_tree: bool = False
    observe_frame: bool = False


def runs_folder(games, data_dir: Path) -> Path:
    """Where the runs go: games.runs_dir, else <data_dir>/games/runs."""
    return Path(games.runs_dir).expanduser() if games.runs_dir else Path(data_dir) / "games" / "runs"


def availability(games) -> str:
    if not games.godot_bridge:
        return "games.godot_bridge is off"
    if not find_godot(games.godot_path):
        return "Godot 4 is not installed (or games.godot_path does not name it)"
    return ""


# --------------------------------------------------------------------------------------------------------------- #
# The episode
# --------------------------------------------------------------------------------------------------------------- #

@dataclass
class _Episode:
    session: GameSession
    log: EpisodeLog
    tracker: CheckTracker
    spec: PlaytestSpec
    observation: dict = field(default_factory=dict)
    refused: int = 0
    frames: int = 0
    step_usec: int = 0
    out_of_frames: bool = False              # the bridge refused a step: the episode's frame limit is reached

    async def send(self, cmd: str, args: dict) -> dict:
        if cmd in ("observe", "step", "hold", "reset"):
            args = {**args, **({"tree": True} if self.spec.observe_tree else {}),
                    **({"frame": True} if self.spec.observe_frame else {})}
        answer = await self.session.call(cmd, **args)
        self.log.command(cmd, args, answer)
        if isinstance(answer.get("observation"), dict):
            self.observation = answer["observation"]
            self.tracker.observe(self.observation)
        if answer.get("ok") and cmd in ("step", "hold"):
            self.frames += int(args.get("frames") or 1)
            self.step_usec += int(answer.get("step_usec") or 0)
        self.out_of_frames = self.out_of_frames or answer.get("error") == FRAME_LIMIT
        return answer

    def refuse(self, cmd: str, args: dict, reason: str) -> None:
        self.refused += 1
        self.log.command(str(cmd), args, {"ok": False, "error": f"refused before sending: {reason}"})

    async def decision(self, commands: list) -> None:
        stepped = False
        for command in commands[:MAX_COMMANDS_PER_DECISION]:
            command = command if isinstance(command, dict) else {}
            cmd = command.get("cmd")
            args = {key: value for key, value in command.items() if key != "cmd"}
            if cmd not in POLICY_COMMANDS:
                self.refuse(cmd, args, "not a command a policy may send")
                continue
            if cmd in ACTION_COMMANDS and not args.get("all") \
                    and not self.session.whitelist.allows(str(args.get("action"))):
                self.refuse(cmd, args, "an action the game does not allow")
                continue
            try:
                await self.send(cmd, args)
            except RequestRefused as exc:                   # malformed fields: refused by the protocol module
                self.refuse(cmd, args, str(exc))
                continue
            stepped = stepped or cmd in ("step", "hold")
            if self.tracker.goal_reached() or self.out_of_frames:
                return
        if not stepped:
            await self.send("step", {"frames": self.spec.frames_per_decision})


async def run_playtest(spec: PlaytestSpec, policy: Policy, games, *, runs_dir: Path) -> dict:
    if not games.godot_bridge:
        raise GamesOff("games.godot_bridge is off: play-tests of real games are switched off")
    checks, problems = parse_checks(spec.checks)
    if problems:
        raise ValueError("; ".join(problems))
    project = Path(spec.project).expanduser()
    folder = Path(runs_dir) / f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}"
    options = RunOptions.from_settings(games, find_godot(games.godot_path), seed=int(spec.seed),
                                       declaration=spec.declaration)
    session = GameSession(project, folder, options)
    began = time.monotonic()
    report = {"goal": spec.goal, "policy": policy.name, "seed": int(spec.seed), "project": str(project),
              "folder": str(folder), "passed": False, "stop_reason": ""}
    episode = None
    try:
        async with session as game:
            header = {"protocol": PROTOCOL, "game": project.name, "goal": spec.goal, "checks": spec.checks,
                      "seed": int(spec.seed), "policy": policy.name, "godot": game.info.get("godot", ""),
                      "project_digest": await asyncio.to_thread(project_digest, project),
                      "whitelist": game.whitelist.as_dict(), "limits": asdict(options.limits)}
            episode = _Episode(game, EpisodeLog(header), CheckTracker(checks, int(game.info.get("physics_fps") or 60)),
                               spec)
            report["stop_reason"] = await _play(episode, policy, spec, game.info)
    except GameRefused as exc:
        report.update(stop_reason=f"refused: {exc}", refused_run=True)
        return report
    except BridgeError as exc:
        report.update(stop_reason=f"the bridge stopped: {exc}", cut_short=True)
    except PolicyFailed as exc:
        report.update(stop_reason=f"the policy failed: {exc}", cut_short=True)
    return _finish(report, session, episode, folder, time.monotonic() - began)


async def _play(episode: _Episode, policy: Policy, spec: PlaytestSpec, info: dict) -> str:
    await episode.send("observe", {})
    for _ in range(max(1, spec.max_decisions)):
        if episode.tracker.goal_reached():
            return "goal reached"
        try:
            commands = await policy.decide(episode.observation, info)
        except Exception as exc:                 # the model's call failed (Ollama stopped...): the episode is cut
            raise PolicyFailed(f"{type(exc).__name__}: {exc}") from exc
        if commands is None:
            return "the policy finished"
        await episode.decision(list(commands))
        if episode.out_of_frames:
            return "episode frame limit reached"
    return "goal reached" if episode.tracker.goal_reached() else "decision limit reached"


def _finish(report: dict, session: GameSession, episode: _Episode | None, folder: Path, wall: float) -> dict:
    end = session.end
    if episode is None:
        report.update(error_lines=end.errors[:5], output_tail=end.output_tail[-10:])
        return report
    seconds = episode.step_usec / 1e6
    sim_fps = round(episode.frames / seconds, 1) if seconds > 0 and episode.frames else None
    results = episode.tracker.results(crashed=end.crashed, errors=end.errors, sim_fps=sim_fps)
    outcome = {"stop_reason": report["stop_reason"], "frames": episode.frames, "refused": episode.refused,
               "checks": [{"kind": row["kind"], "passed": row["passed"]} for row in results],
               "crashed": end.crashed, "last_observation_frame": episode.observation.get("frame")}
    episode.log.finish(outcome)
    log_path = episode.log.write(folder / "episode.jsonl")
    fps = max(1, episode.tracker.physics_fps)
    report.update(
        passed=not report.get("cut_short") and bool(results) and all(row["passed"] for row in results), checks=results,
        commands=session.client.commands if session.client else 0, refused=episode.refused, frames=episode.frames,
        game_seconds=round(episode.frames / fps, 3), sim_fps=sim_fps, wall_seconds=round(wall, 2),
        godot=session.info.get("godot", ""), sandbox="bubblewrap" if session.sandboxed else "none (limits only)",
        whitelist=session.whitelist.as_dict() if session.whitelist else {}, whitelist_refusals=session.refusals,
        exit_code=end.exit_code, killed=end.killed, timed_out=end.timed_out, crashed=end.crashed,
        error_lines=end.errors[:5], log=str(log_path), log_digest=episode.log.digest(),
        last_state=episode.observation.get("state") or {})
    (folder / "report.json").write_text(json.dumps(report, indent=1, sort_keys=True), encoding="utf-8")
    return report


def report_text(report: dict) -> str:
    """The report in a few lines: verdict, why it stopped, each check, the numbers, where the log is."""
    if report.get("refused_run"):
        return f"Play-test not run: {report['stop_reason']}"
    lines = [f"Play-test {'PASSED' if report.get('passed') else 'FAILED'}: {report.get('goal') or '(no goal)'}",
             f"stopped: {report.get('stop_reason')}"]
    for row in report.get("checks") or []:
        lines.append(f"- {row['kind']}: {'ok' if row['passed'] else 'FAILED'} ({row['detail']})")
    lines.append(f"{report.get('frames', 0)} frames = {report.get('game_seconds', 0)} s of game time, "
                 f"{report.get('commands', 0)} commands ({report.get('refused', 0)} refused), "
                 f"{report.get('wall_seconds', 0)} s wall, sandbox {report.get('sandbox')}")
    if report.get("error_lines"):
        lines.append("game errors: " + " | ".join(report["error_lines"][:3]))
    if report.get("log"):
        lines.append(f"episode log: {report['log']}")
    return "\n".join(lines)
