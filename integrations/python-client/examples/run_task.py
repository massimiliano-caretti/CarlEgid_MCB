"""
Run a task: one prompt in a new chat, then its result (EXAMPLES.md, "1. Run a task").

    python integrations/python-client/examples/run_task.py "Summarise README.md in five lines" --cwd ~/project

The engine is this computer's (CARLEGID_URL and CARLEGID_TOKEN choose another one). Nothing runs without your OK: a
permission request stays in CarlEgid's interface for you to answer (approve_step.py answers them from the script).
Exit code 0 when the turn ended well, 1 on an error or an interrupted turn.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))       # from a checkout: no install needed

from carlegid_sdk import CarlEgidOptions, ResultMessage, query  # noqa: E402


async def run_task(prompt: str, options: CarlEgidOptions | None = None, transport: Any = None) -> ResultMessage:
    """One turn in a new chat; its ResultMessage (always the last message of a turn)."""
    result = None
    async for message in query(prompt, options, transport=transport):
        if isinstance(message, ResultMessage):
            result = message
    assert result is not None                                     # query() always ends with a ResultMessage
    return result


def main(argv: list[str] | None = None, transport: Any = None) -> int:
    parser = argparse.ArgumentParser(description="Run one task in CarlEgid and print its answer")
    parser.add_argument("prompt")
    parser.add_argument("--cwd", help="the chat's code folder")
    parser.add_argument("--model", help="the model (default: CarlEgid chooses)")
    args = parser.parse_args(argv)
    options = CarlEgidOptions(cwd=args.cwd, model=args.model)
    result = asyncio.run(run_task(args.prompt, options, transport))
    print(result.result)
    print(f"[chat {result.conversation_id}: {result.num_turns} steps, {result.usage.output_tokens} tokens, "
          f"{result.duration_s} s]")
    if result.denied:
        print("refused:", ", ".join(result.denied))
    if result.is_error:
        print("error:", result.error or "interrupted", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
