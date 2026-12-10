"""
Stream events: every message of a turn as it arrives, then a follow-up in the same chat (EXAMPLES.md, "2. Stream
events").

    python integrations/python-client/examples/stream_events.py "Read README.md" "Now list its setup steps"

Each prompt is one turn of ONE session (one chat). The answer is printed word by word (include_partial_messages),
tool calls and their results on lines of their own, and the turn's numbers at its end. --stop-after N interrupts
each turn after N seconds (CarlEgidClient.interrupt(), from another task): the turn then ends as interrupted.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))       # from a checkout: no install needed

from carlegid_sdk import (CarlEgidClient, CarlEgidOptions, ErrorMessage, Message, PermissionRequest,  # noqa: E402
                          ResultMessage, StatusMessage, SystemMessage, TextDelta, ToolResult, ToolUse)


def describe(message: Message) -> str | None:
    """One message as text (None: nothing to show; an AssistantMessage repeats the streamed text)."""
    if isinstance(message, TextDelta):
        return message.text
    if isinstance(message, SystemMessage):
        return f"[chat {message.conversation_id}]\n"
    if isinstance(message, ToolUse):
        who = f" ({message.agent})" if message.agent else ""
        return f"\n-> {message.name}{who} {message.input}\n"
    if isinstance(message, ToolResult):
        first = message.output.strip().splitlines()[0][:100] if message.output.strip() else ""
        return f"<- {message.name}: {'ok' if message.ok else 'failed'} {first}\n"
    if isinstance(message, PermissionRequest):
        return f"[asks: {message.summary}; {message.decision or 'left to you in CarlEgid'}]\n"
    if isinstance(message, StatusMessage):
        return f"[{message.text}]\n"
    if isinstance(message, ErrorMessage):
        return f"\n[error: {message.text}]\n"
    if isinstance(message, ResultMessage):
        state = "interrupted" if message.interrupted else "error" if message.is_error else "done"
        return (f"\n[{state}: {message.num_turns} steps, {message.usage.output_tokens} tokens, "
                f"{message.duration_s} s]\n")
    return None                                    # AssistantMessage, RawEvent: shown already or not for people


async def stream(prompts: list[str], options: CarlEgidOptions | None = None, transport: Any = None,
                 write: Callable[[str], Any] | None = None, stop_after: float | None = None) -> list[ResultMessage]:
    """Every prompt as one turn of the same chat; the ResultMessage of each turn."""
    options = (options or CarlEgidOptions()).copy(include_partial_messages=True)
    write = write or sys.stdout.write
    results = []
    async with CarlEgidClient(options, transport) as client:
        for prompt in prompts:
            await client.query(prompt)
            stopper = asyncio.create_task(_stop_later(client, stop_after)) if stop_after else None
            async for message in client.receive_response():
                text = describe(message)
                if text:
                    write(text)
                if isinstance(message, ResultMessage):
                    results.append(message)
            if stopper is not None:
                stopper.cancel()
    return results


async def _stop_later(client: CarlEgidClient, seconds: float) -> None:
    await asyncio.sleep(seconds)
    await client.interrupt()                       # POST /api/chat/{id}/stop: the stream ends as interrupted


def main(argv: list[str] | None = None, transport: Any = None) -> int:
    parser = argparse.ArgumentParser(description="Stream the events of one or more turns of one CarlEgid chat")
    parser.add_argument("prompts", nargs="+", help="one turn each, in the same chat")
    parser.add_argument("--cwd", help="the chat's code folder")
    parser.add_argument("--stop-after", type=float, default=None, help="interrupt each turn after N seconds")
    args = parser.parse_args(argv)
    results = asyncio.run(stream(args.prompts, CarlEgidOptions(cwd=args.cwd), transport, stop_after=args.stop_after))
    return 1 if any(result.is_error for result in results) else 0


if __name__ == "__main__":
    sys.exit(main())
