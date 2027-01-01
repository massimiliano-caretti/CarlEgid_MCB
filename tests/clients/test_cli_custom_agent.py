"""
MCPP-D: `carlegid ask|chat|run --agent NAME` sends the turn to one of CarlEgid's custom agents (the chat API's `agent`,
engine/agents/custom), the same as a message starting with @NAME; without the option nothing changes.
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "integrations" / "cli"))

from carlegid_cli.app import Session  # noqa: E402
from carlegid_cli.arguments import build_parser  # noqa: E402


def _session(*argv):
    args = build_parser().parse_args(list(argv))
    return Session(client=None, args=args, out=io.StringIO(), err=io.StringIO(), prompter=None)


def test_the_agent_option_reaches_the_turn():
    for command in ("ask", "chat", "run"):
        body = _session(command, "--agent", "reviewer").body("look at this")
        assert body["agent"] == "reviewer" and body["message"] == "look at this"
    assert "agent" not in _session("ask", "hello").body("hello")
