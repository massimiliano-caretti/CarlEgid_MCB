"""
pi (the pi coding agent, npm @earendil-works/pi-coding-agent) as a coding harness: `pi -p --mode json` with
CarlEgid's own agent folder (PI_CODING_AGENT_DIR, never ~/.pi/agent). The endpoint is a models.json provider of the
"openai-completions" API: the harness-hub card warns that pi must use Chat Completions, not Responses. Project-local
pi files are ignored (--no-approve: no extension of the project runs), thinking off as the adapter was trained.
"""

from __future__ import annotations

import json
from pathlib import Path

from engine.coding.harnesses.base import KEY_ENV, Endpoint, Harness, Launch, Parsed, add, json_lines, tail_text

PROVIDER = "carlegid"


def _text_of(message: dict) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content
    return "".join(str(block.get("text") or "") for block in content or []
                   if isinstance(block, dict) and block.get("type") == "text")


class PiHarness(Harness):
    name = "pi"
    program = "pi"

    def models_file(self, endpoint: Endpoint) -> dict:
        return {"providers": {PROVIDER: {"baseUrl": endpoint.base_url, "api": "openai-completions",
                                         "apiKey": f"${KEY_ENV}", "models": [{"id": endpoint.model}]}}}

    def launch(self, binary: str, task: str, endpoint: Endpoint, state: Path, max_steps: int) -> Launch:
        agent = state / "agent"
        env = {"PI_CODING_AGENT_DIR": str(agent), "PI_OFFLINE": "1", "PI_TELEMETRY": "0"}
        argv = [binary, "-p", "--mode", "json", "--no-session", "--no-approve", "--provider", PROVIDER,
                "--model", endpoint.model, "--thinking", "off", "--", task]
        return Launch(argv, env, {agent / "models.json": json.dumps(self.models_file(endpoint), indent=2)})

    def parse(self, output: str) -> Parsed:
        """Events: one "turn_end" per assistant turn; "message_end" of the assistant carries the text and its usage."""
        parsed, final = Parsed(), ""
        for event in json_lines(output):
            kind = event.get("type")
            message = event.get("message") if isinstance(event.get("message"), dict) else {}
            if kind == "turn_end":
                parsed.steps = (parsed.steps or 0) + 1
            elif kind == "message_end" and message.get("role") == "assistant":
                error = message.get("errorMessage") if message.get("stopReason") == "error" else ""
                final = _text_of(message) or (f"error: {error}" if error else final)
                usage = message.get("usage") if isinstance(message.get("usage"), dict) else {}
                parsed.input_tokens = add(parsed.input_tokens, usage.get("input"))
                parsed.output_tokens = add(parsed.output_tokens, usage.get("output"))
        parsed.final = final.strip() or tail_text(output)
        return parsed
