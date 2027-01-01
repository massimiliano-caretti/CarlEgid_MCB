"""
Who chooses the commands of a play-test: a script, or the main model among the game's declared actions.

A decision is a list of protocol commands ({"cmd": "press", "action": "jump"}, {"cmd": "step", "frames": 30}...);
only POLICY_COMMANDS are accepted from a policy (never hello, info or quit: those are the runner's), and the play-test
checks every action against the whitelist again before sending it.

    ScriptedPolicy(decisions)                    the decisions in order, then done (None)
    ModelPolicy(ask, goal, actions, ...)         one model call per decision: the observation as structured text,
                                                 the answer constrained to a JSON schema whose enums are the
                                                 declared actions ({"press": [...], "tap": [...], "frames": n})
    observation_text(observation) -> str         what the model reads (never the frame's bytes)
    ollama_ask(client, model) -> ask             the main model through the engine's Ollama client
"""

from __future__ import annotations

import json
from typing import Any, Awaitable, Callable, Protocol

POLICY_COMMANDS = frozenset({"press", "release", "hold", "step", "observe", "reset", "pause", "time_scale"})
MAX_TEXT = 4000
HISTORY = 4

Ask = Callable[[list[dict], dict], Awaitable[str]]


class Policy(Protocol):
    name: str

    async def decide(self, observation: dict, info: dict) -> list[dict] | None:
        """The next commands, None when the policy has nothing more to do."""


# --------------------------------------------------------------------------------------------------------------- #
# Scripted
# --------------------------------------------------------------------------------------------------------------- #

class ScriptedPolicy:
    name = "scripted"

    def __init__(self, decisions: list[list[dict]]):
        self.decisions = [list(decision) for decision in decisions]
        self.position = 0

    async def decide(self, observation: dict, info: dict) -> list[dict] | None:
        if self.position >= len(self.decisions):
            return None
        decision = self.decisions[self.position]
        self.position += 1
        return decision


# --------------------------------------------------------------------------------------------------------------- #
# The main model
# --------------------------------------------------------------------------------------------------------------- #

SYSTEM = ("You play a video game through a restricted controller to reach a goal. Each turn you see the game's "
          "state and choose the actions to HOLD during the next frames (press) and the actions to TAP once at the "
          "start (tap), from the allowed actions only. Answer only with the JSON object asked.")


def observation_text(observation: dict) -> str:
    """The observation as short structured lines (state, nodes, held actions, tree), never the frame's bytes."""
    frame = int(observation.get("frame") or 0)
    lines = [f"frame: {frame}", f"held: {', '.join(sorted(observation.get('held') or {})) or 'nothing'}"]
    state = observation.get("state") or {}
    if state:
        lines.append("state: " + ", ".join(f"{key}={json.dumps(value)}" for key, value in sorted(state.items())))
    for path, values in sorted((observation.get("nodes") or {}).items()):
        if values is None:
            lines.append(f"{path}: (not in the scene)")
        else:
            lines.append(f"{path}: " + ", ".join(f"{key}={json.dumps(value)}" for key, value in values.items()))
    if observation.get("tree"):
        rows = [f"{row.get('path')} ({row.get('type')})" for row in observation["tree"][:40]]
        lines.append("scene: " + "; ".join(rows))
    return "\n".join(lines)[:MAX_TEXT]


def answer_schema(actions: list[str], max_frames: int) -> dict:
    listed = {"type": "array", "items": {"type": "string", "enum": list(actions)}, "maxItems": len(actions)}
    return {"type": "object", "properties": {"press": listed, "tap": listed,
                                             "frames": {"type": "integer", "minimum": 1, "maximum": max_frames}},
            "required": ["press", "tap", "frames"]}


def commands_for(answer: dict, actions: list[str], held: dict, max_frames: int) -> list[dict]:
    """The protocol commands of the model's answer: release what is no longer held, press what is new, tap, step."""
    allowed = set(actions)
    press = [a for a in answer.get("press") or [] if isinstance(a, str) and a in allowed]
    tap = [a for a in answer.get("tap") or [] if isinstance(a, str) and a in allowed and a not in press]
    frames = answer.get("frames")
    frames = max(1, min(max_frames, int(frames))) if isinstance(frames, (int, float)) else max_frames
    commands = [{"cmd": "release", "action": a} for a in sorted(held) if a not in press]
    commands += [{"cmd": "press", "action": a} for a in press if a not in held]
    for action in tap:
        commands.append({"cmd": "hold", "action": action, "frames": 1})
        frames -= 1
    if frames >= 1 or not tap:
        commands.append({"cmd": "step", "frames": max(1, frames)})
    return commands


class ModelPolicy:
    name = "model"

    def __init__(self, ask: Ask, goal: str, actions: list[str], *, frames_per_decision: int = 15,
                 max_decisions: int = 60):
        self.ask = ask
        self.goal = goal
        self.actions = list(actions)
        self.frames_per_decision = max(1, int(frames_per_decision))
        self.max_decisions = max(1, int(max_decisions))
        self.decisions = 0
        self.unreadable = 0                      # answers that were not the JSON asked (a plain step was taken)
        self.history: list[str] = []

    async def decide(self, observation: dict, info: dict) -> list[dict] | None:
        if self.decisions >= self.max_decisions:
            return None
        self.decisions += 1
        prompt = (f"Goal: {self.goal}\nAllowed actions: {', '.join(self.actions)}\n"
                  f"Frames per decision: up to {self.frames_per_decision} "
                  f"({info.get('physics_fps') or 60} frames = 1 second)\n"
                  + (f"Your last decisions: {' | '.join(self.history[-HISTORY:])}\n" if self.history else "")
                  + f"Now:\n{observation_text(observation)}\n"
                  'Answer {"press": [...], "tap": [...], "frames": n}.')
        messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}]
        try:
            answer = json.loads(await self.ask(messages, answer_schema(self.actions, self.frames_per_decision)))
        except (ValueError, TypeError):
            answer = None
        if not isinstance(answer, dict):
            self.unreadable += 1
            answer = {"press": list(observation.get("held") or {}), "tap": [], "frames": self.frames_per_decision}
        self.history.append(json.dumps({k: answer.get(k) for k in ("press", "tap", "frames")}, sort_keys=True))
        return commands_for(answer, self.actions, observation.get("held") or {}, self.frames_per_decision)


def ollama_ask(client: Any, model: str) -> Ask:
    """The main model's answer through the engine's Ollama client, constrained to the schema, without thinking."""
    async def ask(messages: list[dict], schema: dict) -> str:
        reply = await client.chat(model, messages, think=False, format=schema)
        return str((reply or {}).get("content") or "")

    return ask
