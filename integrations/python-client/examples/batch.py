"""
Batch: several tasks at once, each in its own chat, at most --parallel running together (EXAMPLES.md, "4. Batch").

    python integrations/python-client/examples/batch.py tasks.txt --parallel 2 --cwd ~/project --report report.json

tasks.txt holds one prompt per line (empty lines and lines starting with # are skipped). Every task is its own
query(), so its own chat in CarlEgid's history; a semaphore keeps at most --parallel of them running (the engine
queues model calls anyway: more than 2-3 at once rarely helps on one GPU). A task that fails does not stop the
others: its error is kept in its outcome. Permission dialogs are denied (nobody is watching a batch): give the
tasks what they need with --allow rules such as "Bash(pytest:*)", or see approve_step.py for a callback.
For a folder of files processed overnight by the engine itself, see carlegid_sdk's tonight() / for_each_file().
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))       # from a checkout: no install needed

from carlegid_sdk import CarlEgidOptions, ResultMessage, query  # noqa: E402


@dataclass
class Outcome:
    index: int
    prompt: str
    ok: bool = False
    conversation_id: str | None = None
    answer: str = ""
    error: str = ""
    steps: int = 0
    output_tokens: int = 0
    seconds: float = 0.0


async def run_one(index: int, prompt: str, options: CarlEgidOptions, transport: Any,
                  limit: asyncio.Semaphore) -> Outcome:
    outcome = Outcome(index, prompt)
    async with limit:                                         # at most `parallel` tasks inside at once
        started = time.monotonic()
        try:
            async for message in query(prompt, options.copy(), transport=transport):     # options of its own
                if isinstance(message, ResultMessage):
                    outcome.ok, outcome.error = not message.is_error, message.error
                    outcome.conversation_id, outcome.answer = message.conversation_id, message.result
                    outcome.steps, outcome.output_tokens = message.num_turns, message.usage.output_tokens
        except Exception as exc:                              # this task only: the others go on
            outcome.ok, outcome.error = False, f"{type(exc).__name__}: {exc}"
        outcome.seconds = round(time.monotonic() - started, 1)
    return outcome


async def run_batch(prompts: list[str], options: CarlEgidOptions | None = None, parallel: int = 2,
                    transport: Any = None) -> list[Outcome]:
    """Every prompt as its own chat, at most `parallel` at once; the outcomes in the prompts' order."""
    if parallel < 1:
        raise ValueError("parallel must be at least 1")
    options = options or CarlEgidOptions(permission_fallback="deny")
    limit = asyncio.Semaphore(parallel)
    return list(await asyncio.gather(*(run_one(index, prompt, options, transport, limit)
                                       for index, prompt in enumerate(prompts))))


def read_prompts(path: str | Path) -> list[str]:
    lines = Path(path).expanduser().read_text(encoding="utf-8").splitlines()
    return [line.strip() for line in lines if line.strip() and not line.lstrip().startswith("#")]


def main(argv: list[str] | None = None, transport: Any = None) -> int:
    parser = argparse.ArgumentParser(description="Run several CarlEgid tasks at once, each in its own chat")
    parser.add_argument("tasks", help="a text file: one prompt per line")
    parser.add_argument("--parallel", type=int, default=2, help="tasks running together (default 2)")
    parser.add_argument("--cwd", help="the code folder of every task's chat")
    parser.add_argument("--allow", action="append", default=[], help='an allow rule, e.g. "Bash(pytest:*)"')
    parser.add_argument("--report", help="also write every outcome to this JSON file")
    args = parser.parse_args(argv)
    options = CarlEgidOptions(cwd=args.cwd, allowed_tools=args.allow, permission_fallback="deny")
    outcomes = asyncio.run(run_batch(read_prompts(args.tasks), options, args.parallel, transport))
    for outcome in outcomes:
        state = "ok" if outcome.ok else f"FAILED ({outcome.error or 'interrupted'})"
        print(f"{outcome.index + 1:>3}. {state:<10} {outcome.seconds:>6} s  chat {outcome.conversation_id}  "
              f"{outcome.prompt[:60]}")
    if args.report:
        Path(args.report).expanduser().write_text(json.dumps([asdict(o) for o in outcomes], indent=1), encoding="utf-8")
    failed = sum(not outcome.ok for outcome in outcomes)
    print(f"{len(outcomes) - failed} done, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
