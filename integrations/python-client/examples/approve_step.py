"""
Approve a step: the script answers CarlEgid's permission dialogs with its own rules (EXAMPLES.md, "3. Approve a
permission step").

    python integrations/python-client/examples/approve_step.py "Run the tests and fix the first failure" --cwd ~/project

can_use_tool() below allows reading files and running the test commands of ALLOWED_COMMANDS, denies the rest, and
leaves anything destructive to you (an "allow" for a destructive request is turned into "ask" by the SDK anyway: a
script never approves deleting or overwriting your files): that dialog waits for you in CarlEgid's interface.
--unattended (nobody watching): a destructive request is denied too, so the turn never waits.
"""

from __future__ import annotations

import argparse
import asyncio
import functools
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))       # from a checkout: no install needed

from carlegid_sdk import (Allow, CarlEgidOptions, Deny, PermissionRequest, ResultMessage,  # noqa: E402
                          ToolPermissionContext, query)

READ_ONLY = ("read_file",)
ALLOWED_COMMANDS = ("pytest", "python -m pytest", "git status", "git diff")


def can_use_tool(tool: str, arguments: dict, context: ToolPermissionContext, unattended: bool = False) -> Any:
    """The script's answer to one dialog: "allow" / Allow(), "deny" / Deny(reason), or "ask" (left to you)."""
    if context.destructive:
        return "deny" if unattended else "ask"                # yours to decide, never the script's
    if tool in READ_ONLY:
        return Allow()                                        # allow_once; Allow(always=True): the rest of the chat
    command = str(arguments.get("command") or "").strip()
    if tool == "run_shell" and any(command == c or command.startswith(c + " ") for c in ALLOWED_COMMANDS):
        return "allow"
    return Deny(f"{tool} is not in this script's list")


async def approve(prompt: str, options: CarlEgidOptions | None = None, transport: Any = None,
                  unattended: bool = False) -> tuple[list[PermissionRequest], ResultMessage]:
    """One turn with can_use_tool answering its dialogs; the dialogs (each with the decision sent) and the result."""
    callback = functools.partial(can_use_tool, unattended=True) if unattended else can_use_tool
    options = (options or CarlEgidOptions()).copy(can_use_tool=callback)
    asked, result = [], None
    async for message in query(prompt, options, transport=transport):
        if isinstance(message, PermissionRequest):
            asked.append(message)
            print(f"[{message.tool}: {message.summary} -> {message.decision or 'left to you'}]")
        elif isinstance(message, ResultMessage):
            result = message
    assert result is not None
    return asked, result


def main(argv: list[str] | None = None, transport: Any = None) -> int:
    parser = argparse.ArgumentParser(description="Run a task whose permission dialogs this script answers")
    parser.add_argument("prompt")
    parser.add_argument("--cwd", help="the chat's code folder")
    parser.add_argument("--unattended", action="store_true", help="nobody watching: deny destructive requests too")
    args = parser.parse_args(argv)
    asked, result = asyncio.run(approve(args.prompt, CarlEgidOptions(cwd=args.cwd), transport, args.unattended))
    print(result.result)
    print(f"[{len(asked)} dialogs; refused: {', '.join(result.denied) or 'none'}]")
    return 1 if result.is_error else 0


if __name__ == "__main__":
    sys.exit(main())
