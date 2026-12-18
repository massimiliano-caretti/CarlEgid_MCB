"""
The model's resolution of a code conflict: BOTH sides and their base are shown, with what each side was for, and the
model is told to keep both intents. It answers one resolved text per conflict block; code then splices them in and
checks the result (no conflict marker left, the file still parses: engine/coding/workspace/edit_guard.py). A reply
that is not one block per conflict, or a file that does not parse, is no resolution: the run is left for the user.

The model is reached through `ask(prompt) -> reply` (the chat's model in production: engine/agents/delegation/
run_merge.py; a scripted function in the tests), so this module never picks a model or a backend.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable

from engine.coding.run_merge.text_merge import ConflictBlock, TextMerge, has_markers, splice
from engine.core.i18n import msg

Ask = Callable[[str], Awaitable[str]]

MAX_PROMPT_CHARS = 24_000           # beyond this the conflict is too large to show whole: left for the user
MAX_INTENT_CHARS = 1500
_RESOLVED = re.compile(r"<<<RESOLVED\s+(\d+)>>>\n?(.*?)<<<END>>>", re.S)
_FENCE = re.compile(r"^```[\w+-]*\n(.*?)\n?```\s*$", re.S)

PROMPT = """Two changes to the same file conflict. Merge them so that BOTH intents are kept: the result must do what \
the project's version does AND what the run's version adds. Never drop one side's change, never answer with one side \
copied whole unless the other side's change is already contained in it.

File: {path}

The project's version ("project") is what the file holds now: {ours_intent}
The run's version ("run") was written by an isolated run for this task: {theirs_intent}
"base" is the content both started from.

{blocks}

Answer with exactly {count} block(s), one per conflict, each holding ONLY the merged lines that replace that conflict \
(no conflict markers, no explanation, no ``` fences), in this form:
<<<RESOLVED 1>>>
merged lines
<<<END>>>"""


@dataclass
class Resolution:
    text: str | None                 # the whole merged file (None: not resolved)
    reason: str = ""                 # why not (a msg(): the report shows it translated)


def _lines(lines: list[str]) -> str:
    return "".join(lines) if lines else "(nothing)\n"


def build_prompt(path: str, blocks: list[ConflictBlock], ours_intent: str, theirs_intent: str) -> str:
    parts = []
    for number, block in enumerate(blocks, 1):
        parts.append(f"Conflict {number} (line {block.line}):\n--- context before\n{_lines(block.before)}"
                     f"--- project\n{_lines(block.ours)}--- base\n{_lines(block.base)}--- run\n{_lines(block.theirs)}"
                     f"--- context after\n{_lines(block.after)}")
    return PROMPT.format(path=path, ours_intent=ours_intent[:MAX_INTENT_CHARS] or "the user's current file",
                         theirs_intent=theirs_intent[:MAX_INTENT_CHARS], blocks="\n".join(parts), count=len(blocks))


def parse_reply(reply: str, count: int) -> list[str] | None:
    """The resolved text of each block in order (None when the reply does not give exactly `count` blocks)."""
    found = {int(number): body for number, body in _RESOLVED.findall(reply or "")}
    if sorted(found) != list(range(1, count + 1)):
        return None
    texts = []
    for number in range(1, count + 1):
        body = found[number]
        fenced = _FENCE.match(body.strip("\n") + "\n") if body.lstrip().startswith("```") else None
        texts.append((fenced.group(1) + "\n") if fenced else body)
    return texts


def syntax_problem(path: str, before: str | None, after: str) -> str:
    """Why the merged file cannot be kept ("" = it parses as well as the project's version did)."""
    from engine.coding.workspace.edit_guard import check_edit

    if has_markers(after):
        return "conflict markers left in the file"
    return check_edit(Path(path), before, after) or ""


async def resolve(path: str, merged: TextMerge, ours: str, ours_intent: str, theirs_intent: str,
                  ask: Ask | None) -> Resolution:
    """The model's resolution of every conflict block of `merged`, checked; Resolution(None, reason) otherwise."""
    if ask is None:
        return Resolution(None, msg("{path}: no model available to resolve the conflict", path=path))
    prompt = build_prompt(path, merged.blocks, ours_intent, theirs_intent)
    if len(prompt) > MAX_PROMPT_CHARS:
        return Resolution(None, msg("{path}: the conflict is too large to resolve automatically ({count} blocks)",
                                    path=path, count=len(merged.blocks)))
    try:
        reply = await ask(prompt)
    except Exception as exc:                     # the model is optional: the run is then left for the user
        return Resolution(None, msg("{path}: the model could not answer: {error}", path=path, error=str(exc)[:200]))
    texts = parse_reply(reply, len(merged.blocks))
    if texts is None:
        return Resolution(None, msg("{path}: the model's answer did not resolve every conflict block", path=path))
    text = splice(merged.text, texts)
    problem = await asyncio.to_thread(syntax_problem, path, ours, text)
    return Resolution(None, msg("{path}: the model's resolution does not parse: {problem}", path=path,
                                problem=problem.splitlines()[0])) if problem else Resolution(text)
