"""
The contract every coding-harness adapter follows: what it launches (program, arguments, environment, its config
files in CarlEgid's own folder) and how its output becomes a final message with its token and step counts.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator

# The variable that carries the endpoint's key into the harness: the configs name it, the key is never on disk
KEY_ENV = "CARLEGID_HARNESS_API_KEY"


# --------------------------------------------------------------------------- #
# What a harness launch and its parsed output are
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class Endpoint:
    """The OpenAI-compatible endpoint a harness calls: its base URL (ending in /v1) and the model alias."""
    base_url: str
    model: str


@dataclass
class Launch:
    argv: list[str]
    env: dict[str, str] = field(default_factory=dict)
    files: dict[Path, str] = field(default_factory=dict)      # config files written before the run (CarlEgid's copy)


@dataclass
class Parsed:
    final: str = ""
    input_tokens: int | None = None
    output_tokens: int | None = None
    steps: int | None = None


class Harness:
    """One external coding agent. Subclasses set name / program and build the launch and the parse."""
    name = ""
    program = ""                          # the executable's name on the PATH
    version_args: tuple[str, ...] = ("--version",)

    def launch(self, binary: str, task: str, endpoint: Endpoint, state: Path, max_steps: int) -> Launch:
        raise NotImplementedError

    def parse(self, output: str) -> Parsed:
        raise NotImplementedError


# --------------------------------------------------------------------------- #
# Shared helpers of the adapters
# --------------------------------------------------------------------------- #

def xdg_env(state: Path) -> dict[str, str]:
    """XDG folders inside the harness's state folder: the user's own ~/.config, ~/.local/share stay untouched."""
    return {"XDG_CONFIG_HOME": str(state / "config"), "XDG_DATA_HOME": str(state / "data"),
            "XDG_CACHE_HOME": str(state / "cache"), "XDG_STATE_HOME": str(state / "state")}


def json_lines(output: str) -> Iterator[dict]:
    """The JSON objects of a line-delimited event stream; other lines (logs, warnings) are skipped."""
    for line in output.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            yield item


def add(total: int | None, value) -> int | None:
    """A token counter that stays None until the harness reports a number."""
    return (total or 0) + int(value) if isinstance(value, (int, float)) else total


def tail_text(output: str, limit: int = 2000) -> str:
    """The end of a plain-text output, the final message of a harness that prints no events."""
    text = output.strip()
    return text if len(text) <= limit else "…" + text[-limit:]
