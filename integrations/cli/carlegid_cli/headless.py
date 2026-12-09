"""
Headless options of `carlegid ask` / `run` / `chat` for scripts and CI (the flags of Claude Code's `claude -p`):

  --allowed-tools RULES       allow rules of this request: tool names or Claude Code rules ("Bash(git status:*)",
                              "Read(src/**)", "WebFetch(domain:example.com)"; repeatable, or comma / space separated)
  --disallowed-tools RULES    deny rules of this request (a whole-tool deny takes the tool out of the turn)
  --permission-mode MODE      ask (default: the engine's dialogs) | accept_edits (file edits inside the project need
                              no dialog: allow rules Edit / Write / NotebookEdit on ./**) | plan (plan mode: read-only
                              tools, the answer is a plan) | full (the chat's "approve all": outward actions, the
                              destructive guard and the always-asked dialogs still ask)
  --system-prompt TEXT        instructions appended to CarlEgid's system prompt for this chat (they never replace it:
  --append-system-prompt TEXT CarlEgid's rules, tools and permissions stay); both flags may be given
  --max-turns N               at most N agent steps in the turn (it only lowers the engine's own limit)
  --cwd DIR                   run in DIR: the chat's code folder (unless --project names another) and the base of
                              the CLI's relative paths (--image, --output-schema)
  --resume ID                 continue the chat ID (as --chat; --continue / -c continues the last CLI chat)
  --output-format FORMAT      text (default) | json (one JSON object at the end: result, chat id, exit code,
                              denied, error, stats) | stream-json (every engine event as one JSON line, as --json)

The rules travel on the chat request as an extra rule layer of the engine's permission rules
(engine/security/permissions/request_rules.py): deny > ask > allow over every source, an allow never skips the
dialogs that always ask, and a network user's allow rules are dropped. The instructions go into the stable part of
the system prompt (the same text on every turn keeps the prompt cache: the REPL sends it with every message; pass
the flags again with --resume / --continue).
"""

from __future__ import annotations

import argparse
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

PERMISSION_MODES = ("ask", "accept_edits", "plan", "full")
OUTPUT_FORMATS = ("text", "json", "stream-json")
ACCEPT_EDITS_RULES = ("Edit(./**)", "Write(./**)", "NotebookEdit(./**)")
MAX_RULES = 200
MAX_PROMPT_CHARS = 20_000            # the engine's limit of system_prompt_append


# --------------------------------------------------------------------------- #
# Arguments
# --------------------------------------------------------------------------- #

def add_arguments(common: argparse.ArgumentParser) -> None:
    """The headless flags, on the parser shared by ask / chat / run."""
    common.add_argument("--allowed-tools", "--allowedTools", dest="allowed_tools", metavar="RULES", action="append",
                        help='tools allowed without a dialog: names or rules like "Bash(git status:*)" (repeatable)')
    common.add_argument("--disallowed-tools", "--disallowedTools", dest="disallowed_tools", metavar="RULES",
                        action="append", help='tools refused in this request: names or rules (repeatable)')
    common.add_argument("--permission-mode", choices=PERMISSION_MODES, default="ask",
                        help="ask (default) | accept_edits | plan | full")
    common.add_argument("--system-prompt", metavar="TEXT",
                        help="instructions appended to CarlEgid's system prompt for this chat (never replacing it)")
    common.add_argument("--append-system-prompt", metavar="TEXT", help="more instructions appended after them")
    common.add_argument("--max-turns", type=int, metavar="N", help="at most N agent steps in the turn")
    common.add_argument("--cwd", metavar="DIR", help="run in DIR (the chat's code folder unless --project is given)")
    common.add_argument("--resume", "-r", metavar="ID", help="continue the chat with this id (as --chat)")
    common.add_argument("--output-format", choices=OUTPUT_FORMATS, default="text",
                        help="text (default) | json (one object at the end) | stream-json (events as JSON lines)")


def split_rules(values: list[str] | None) -> list[str]:
    """Rules from repeated flags, each a comma / space separated list; separators inside (...) belong to the rule."""
    rules: list[str] = []
    for value in values or []:
        current, depth = "", 0
        for char in str(value):
            if char == "(":
                depth += 1
            elif char == ")" and depth:
                depth -= 1
            if depth == 0 and char in ", \t\n":
                if current.strip():
                    rules.append(current.strip())
                current = ""
                continue
            current += char
        if current.strip():
            rules.append(current.strip())
    return list(dict.fromkeys(rules))[:MAX_RULES]


# --------------------------------------------------------------------------- #
# What the flags add to the chat request
# --------------------------------------------------------------------------- #

@dataclass
class Headless:
    allow: list[str] = field(default_factory=list)
    deny: list[str] = field(default_factory=list)
    mode: str = "ask"
    instructions: str = ""
    max_steps: int | None = None
    output_format: str = "text"

    def fields(self) -> dict[str, Any]:
        """The chat-request fields (none at the defaults: the request is the one of before)."""
        body: dict[str, Any] = {}
        allow = list(dict.fromkeys(self.allow + (list(ACCEPT_EDITS_RULES) if self.mode == "accept_edits" else [])))
        if allow or self.deny:
            body["permission_rules"] = {"allow": allow, "deny": list(self.deny)}
        if self.mode == "plan":
            body["plan_mode"] = True
        elif self.mode == "full":
            body["full_access"] = True
        if self.instructions:
            body["system_prompt_append"] = self.instructions
        if self.max_steps:
            body["max_steps"] = self.max_steps
        return body


def from_args(args: argparse.Namespace) -> Headless:
    """The headless options of the command line (ValueError naming a wrong value)."""
    max_turns = getattr(args, "max_turns", None)
    if max_turns is not None and max_turns < 1:
        raise ValueError("--max-turns must be at least 1")
    texts = [str(text).strip() for text in (getattr(args, "system_prompt", None),
                                            getattr(args, "append_system_prompt", None)) if text and str(text).strip()]
    instructions = "\n\n".join(texts)
    if len(instructions) > MAX_PROMPT_CHARS:
        raise ValueError(f"--system-prompt / --append-system-prompt: at most {MAX_PROMPT_CHARS} characters")
    return Headless(allow=split_rules(getattr(args, "allowed_tools", None)),
                    deny=split_rules(getattr(args, "disallowed_tools", None)),
                    mode=getattr(args, "permission_mode", None) or "ask", instructions=instructions,
                    max_steps=max_turns, output_format=getattr(args, "output_format", None) or "text")


def apply_cwd(args: argparse.Namespace) -> None:
    """--cwd: the process moves there; it becomes the code folder unless --project names one (ValueError)."""
    folder = getattr(args, "cwd", None)
    if not folder:
        return
    path = Path(folder).expanduser()
    if not path.is_dir():
        raise ValueError(f"--cwd: not a folder: {folder}")
    os.chdir(path)
    if hasattr(args, "project") and not args.project:
        args.project = str(path.resolve())


def json_result(result: Any, exit_code: int, conversation_id: str | None) -> str:
    """--output-format json: the one object printed at the end of the turn. "result" is the last answer the engine
    saved (a turn that worked in several steps saves one message per step; their tokens together repeat earlier
    drafts), or the streamed text when no answer was saved."""
    return json.dumps({"type": "result", "conversation_id": conversation_id,
                       "result": getattr(result, "final", "") or result.text,
                       "exit_code": exit_code, "is_error": exit_code != 0, "denied": result.denied,
                       "interrupted": result.interrupted, "error": result.error, "stats": result.stats},
                      ensure_ascii=False)
