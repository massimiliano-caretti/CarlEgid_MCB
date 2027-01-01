"""
OpenCode (opencode.ai) as a coding harness: `opencode run --format json` with CarlEgid's own config file
(OPENCODE_CONFIG + XDG folders in CarlEgid's state folder, never ~/.config/opencode). The provider is the
OpenAI-compatible one of the harness-hub card, Chat Completions; the web tools are denied, file edits and shell
commands allowed (CarlEgid's sandbox and approval already bound them).
"""

from __future__ import annotations

import json
from pathlib import Path

from engine.coding.harnesses.base import KEY_ENV, Endpoint, Harness, Launch, Parsed, add, json_lines, tail_text, xdg_env

PROVIDER = "carlegid"


class OpenCodeHarness(Harness):
    name = "opencode"
    program = "opencode"

    def config(self, endpoint: Endpoint, max_steps: int) -> dict:
        return {
            "$schema": "https://opencode.ai/config.json",
            "provider": {PROVIDER: {
                "npm": "@ai-sdk/openai-compatible", "name": "CarlEgid",
                "options": {"baseURL": endpoint.base_url, "apiKey": f"{{env:{KEY_ENV}}}"},
                "models": {endpoint.model: {"name": endpoint.model}}}},
            "model": f"{PROVIDER}/{endpoint.model}",
            "autoupdate": False,
            "share": "disabled",
            "agent": {"build": {"steps": max_steps}},
            "permission": {"edit": "allow", "bash": "allow", "webfetch": "deny", "websearch": "deny"},
        }

    def launch(self, binary: str, task: str, endpoint: Endpoint, state: Path, max_steps: int) -> Launch:
        path = state / "opencode.json"
        env = {**xdg_env(state), "OPENCODE_CONFIG": str(path), "OPENCODE_DISABLE_AUTOUPDATE": "1"}
        argv = [binary, "run", "--format", "json", "--model", f"{PROVIDER}/{endpoint.model}", "--", task]
        return Launch(argv, env, {path: json.dumps(self.config(endpoint, max_steps), indent=2)})

    def parse(self, output: str) -> Parsed:
        """Events: "text" parts (the answer), one "step_finish" per model step with its tokens."""
        parsed, texts = Parsed(), []
        for event in json_lines(output):
            kind = str(event.get("type") or "").replace("-", "_")
            part = event.get("part") if isinstance(event.get("part"), dict) else {}
            if kind == "text" and part.get("text"):
                texts.append(str(part["text"]))
            elif kind == "step_finish":
                parsed.steps = (parsed.steps or 0) + 1
                tokens = part.get("tokens") if isinstance(part.get("tokens"), dict) else {}
                parsed.input_tokens = add(parsed.input_tokens, tokens.get("input"))
                parsed.output_tokens = add(parsed.output_tokens, tokens.get("output"))
        parsed.final = texts[-1].strip() if texts else tail_text(output)
        return parsed
