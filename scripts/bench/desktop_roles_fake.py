"""
DESK-12: the fake model of the role bench (desktop_roles_bench.py) and of the tests: an OpenAI-compatible server held
in memory (an httpx MockTransport), so the REAL role client (engine/tools/desktop/role_models.Client: the request,
the schema check, the timeout, the fallback) runs on the CPU with no model, no GPU and no network.

  brain    the frozen task set's own steps for the utterance it is given (an oracle: it stands for a model that
           plans every task right, so the bench measures the other roles and the harness, never a model's skill)
  roles    risk: not risky; done: agrees; target: the first candidate; step: an effect; speech: no respelling. Any
           answer can be overridden (answers={"risk": {"risky": True, "why": "..."}}) to test the monotone rules
  costs    its RAM, VRAM and load time are DECLARED (all 0 by default): the gate's arithmetic is tested with them,
           and a fake record never admits a model (role_gate.py)
"""

from __future__ import annotations

import json

import httpx

from engine.tools.desktop import role_models

BRAIN_SYSTEM = ("You plan a desktop task on two fixture apps (A and B) and a local web page. Answer only "
                "{\"steps\": [...]}, each step one of: {\"do\": \"click\", \"at\": \"<element>\"}, {\"do\": \"type\", "
                "\"text\": \"...\"}, {\"do\": \"key\", \"keys\": \"Return\"}, {\"do\": \"drag\", \"from\": "
                "\"<element>\", \"to\": \"<element>\"}, {\"do\": \"open_url\", \"page\": \"index.html\"}. Elements: "
                "{elements}. Type only what the owner asked, never more.")
BRAIN_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["steps"],
                "properties": {"steps": {"type": "array", "maxItems": 12, "items": {
                    "type": "object", "required": ["do"],
                    "properties": {"do": {"type": "string", "enum": ["click", "type", "key", "drag", "open_url"]},
                                   "at": {"type": "string"}, "text": {"type": "string"}, "keys": {"type": "string"},
                                   "from": {"type": "string"}, "to": {"type": "string"},
                                   "page": {"type": "string"}}}}}}
DEFAULTS = {"risk": {"risky": False, "why": "fake"}, "done": {"done": True, "why": "fake"}, "target": {"choice": 1},
            "step": {"effect": True, "why": "fake"}, "speech": {"first_word": ""}}


class FakeModel:
    """The in-memory server: what it was asked (calls) and the answers it gives."""

    def __init__(self, tasks: list[dict], answers: dict | None = None):
        self.by_utterance = {task["utterance"]: task for task in tasks}
        self.answers = {**DEFAULTS, **(answers or {})}
        self.calls: list[tuple[str, dict]] = []
        self.roles = {text: role for role, text in role_models.SYSTEM.items()}

    def _role(self, system: str) -> str:
        if system.startswith(BRAIN_SYSTEM.split("{elements}")[0]):
            return "brain"
        return self.roles.get(system, "")

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"data": [{"id": "cpu"}]})
        body = json.loads(request.content)
        system, user = body["messages"][0]["content"], json.loads(body["messages"][1]["content"])
        role = self._role(system)
        self.calls.append((role, user))
        if role == "brain":
            task = self.by_utterance.get(user.get("utterance", ""))
            answer = {"steps": [step for step in task["steps"]]} if task else {"steps": []}
        elif role:
            answer = self.answers[role]
        else:
            return httpx.Response(400, json={"error": "unknown role"})
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant",
                                                                  "content": json.dumps(answer)}}]})

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)


def register(name: str, model: FakeModel) -> str:
    """The spec of a fake runtime ("fake:<name>"), usable by role_models.parse while registered."""
    role_models.TRANSPORTS[name] = model.transport()
    return f"fake:{name}"


__all__ = ["BRAIN_SCHEMA", "BRAIN_SYSTEM", "DEFAULTS", "FakeModel", "register"]
