"""
Hermes Agent (NousResearch) as a coding harness: `hermes chat --oneshot --format stream-json` with CarlEgid's own
HERMES_HOME (its config.yaml there, never ~/.hermes). The provider is "custom" (an OpenAI-compatible base URL, the
key read from the environment by Hermes' ${VAR} expansion); the task comes from a file (--query-file: nothing in it
is parsed as an option); only the file, terminal and todo toolsets (no web, browser or delegation); its own
approval prompts are skipped because CarlEgid's dialog and sandbox already bound the run.
"""

from __future__ import annotations

import os
from pathlib import Path

from engine.coding.harnesses.base import KEY_ENV, Endpoint, Harness, Launch, Parsed, add, json_lines, tail_text

TOOLSETS = "file,terminal,todo"


def _yaml_string(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


class HermesHarness(Harness):
    name = "hermes"
    program = "hermes"

    def config(self, endpoint: Endpoint, max_steps: int) -> str:
        return (f"model:\n  default: {_yaml_string(endpoint.model)}\n  provider: custom\n"
                f"  base_url: {_yaml_string(endpoint.base_url)}\n  api_key: \"${{{KEY_ENV}}}\"\n"
                f"agent:\n  max_turns: {int(max_steps)}\n")

    def launch(self, binary: str, task: str, endpoint: Endpoint, state: Path, max_steps: int) -> Launch:
        home = state / "home"
        query = state / "task.txt"
        argv = [binary, "chat", "--oneshot", "--query-file", str(query), "--format", "stream-json",
                "--provider", "custom", "--model", endpoint.model, "--toolsets", TOOLSETS,
                "--max-turns", str(int(max_steps)), "--yolo", "--source", "tool"]
        env = {"HERMES_HOME": str(home), "HERMES_RUNTIME_DIR": runtime_dir()}
        return Launch(argv, env, {home / "config.yaml": self.config(endpoint, max_steps), query: task})

    def parse(self, output: str) -> Parsed:
        """Events: "tool_use" per tool call; the closing "result" has the whole reply, its tokens and any error."""
        parsed, deltas, tools = Parsed(), [], 0
        for event in json_lines(output):
            kind = event.get("type")
            if kind == "text":
                deltas.append(str(event.get("text") or ""))
            elif kind == "tool_use":
                tools += 1
            elif kind == "result":
                tokens = event.get("tokens") if isinstance(event.get("tokens"), dict) else {}
                parsed.input_tokens = add(parsed.input_tokens, tokens.get("input"))
                parsed.output_tokens = add(parsed.output_tokens, tokens.get("output"))
                text = str(event.get("text") or "").strip()
                error = str(event.get("error") or "").strip()
                parsed.final = text or (f"error: {error}" if error else "")
        parsed.steps = tools or None
        parsed.final = parsed.final or "".join(deltas).strip() or tail_text(output)
        return parsed


def runtime_dir() -> str:
    """Hermes' own tools (its pinned uv and Python) stay where the installer put them, read through HERMES_RUNTIME_DIR."""
    return os.environ.get("HERMES_RUNTIME_DIR") or str(Path.home() / ".hermes" / "tools")
