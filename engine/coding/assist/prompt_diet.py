"""
Prompt diet of a coding turn (agent.prompt_diet: off | auto = size class small | on; off until a GPU run).

Every model call sends the whole prompt again; the backend reads only what is new since the previous call (the cached
prefix), so a token cut from a message is saved once in prompt reading and on every later call in the prompt size. The
night trial ca0-new3arm-r1 (docs/research/2026-12-22-prompt-diet.md, measured by scripts/bench/prompt_diet.py) sent
13.7k prompt tokens per call against OpenHands' 11.0k. This module cuts what the model already has, never by
truncating, and never in a message already sent: every cut is made when a text is first added, so later requests
render it byte for byte the same (the prefix cache keeps working; the replay checks it).

What is cut, with the setting on for the turn's model (the tool schemas and descriptions are NOT touched):

  system prompt   a coding turn gets CODING_SANDBOX (prompts.py) instead of the general "## Working method": the
                  coding method says it replaces it; the sentences it lacks (sandbox, install_package, a denied
                  permission) are kept. Built in prompts.build_orchestrator_prompt (PromptContext.prompt_diet).
  notes           at the step boundary (prompting._flush_notes, notes()):
                    - lines a note quotes from a tool result of the SAME step (the result right above it: a
                      debugging note re-quoting the failure) become one pointer line (requoted());
                    - the project root is dropped from the paths a note names (relative_paths());
  step back       the attempts already listed by the previous step back of the turn become one line
                  (attempts.AttemptsLog.step_back_note(since_previous=True)).
  failing test    the pre-fetched failure loses pytest's own frames and its warnings summary (drop_pytest_noise()):
                  the 2,500 characters it may show are then the project's frames.

The functions on texts are pure, so scripts/bench/prompt_diet.py replays exactly what the engine would send.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.core.service_views import SettingsView

logger = logging.getLogger(__name__)

SETTING = "prompt_diet"
REQUOTE_MIN_LINES = 3                   # a quoted block shorter than this stays (a line or two is a cheap reminder)
REQUOTE_MIN_CHARS = 120
REQUOTE_POINTER = "[the same {lines} lines as the {tool} result above]"
MIN_ROOT_PARTS = 3                      # a project root shorter than /a/b/c is never stripped (too generic)
# Tools whose stored result is not the text the hooks saw (find_tools rewrites it): never a quote source
REWRITTEN_OUTPUTS = frozenset({"find_tools"})

# pytest --tb=native: a frame line, the source lines under it, the caret line; frames of pytest itself
FRAME = re.compile(r'^\s*File "([^"]+)", line \d+, in ')
PYTEST_MACHINERY = re.compile(r"[/\\](?:_pytest|pluggy)[/\\]")
WARNINGS_SECTION = re.compile(r"^=+ warnings summary =+\s*$")
SECTION = re.compile(r"^=+ .+ =+\s*$")
DROPPED_FRAMES = "  [{count} frames inside pytest itself, not shown]"
DROPPED_WARNINGS = "[pytest's warnings summary ({count} lines) not shown]"


# --------------------------------------------------------------------------- #
# Pure functions on texts (the engine and the replay use the same)
# --------------------------------------------------------------------------- #

def drop_pytest_noise(text: str) -> str:
    """A pytest output without the frames of pytest / pluggy themselves and without the warnings summary; every
    frame of the project and of the libraries it calls stays, and a line says what was left out."""
    lines = (text or "").splitlines()
    out: list[str] = []
    index, dropped = 0, 0
    while index < len(lines):
        line = lines[index]
        if WARNINGS_SECTION.match(line):
            end = index + 1
            while end < len(lines) and not SECTION.match(lines[end]):
                end += 1
            out.append(DROPPED_WARNINGS.format(count=end - index - 1))
            index = end
            continue
        match = FRAME.match(line)
        if match and PYTEST_MACHINERY.search(match.group(1)):
            end = index + 1                     # the frame's source and caret lines: indented deeper, not a frame
            while end < len(lines) and lines[end].startswith("    ") and not FRAME.match(lines[end]):
                end += 1
            dropped += 1
            index = end
            continue
        if dropped:
            out.append(DROPPED_FRAMES.format(count=dropped))
            dropped = 0
        out.append(line)
        index += 1
    if dropped:
        out.append(DROPPED_FRAMES.format(count=dropped))
    return "\n".join(out)


def relative_paths(text: str, root: str) -> str:
    """The project root dropped from the paths a text names (with or without its leading slash: a small model often
    writes 'home/user/project/x.py'); the root itself, alone, stays, and so does a path inside a URL or a longer path
    (file:///root/x, /mnt/root/x: the character before it is a word character, ':', '/' or '.')."""
    root = (root or "").strip().rstrip("/")
    if not text or len([part for part in root.split("/") if part]) < MIN_ROOT_PARTS:
        return text
    pattern = re.compile(r"(?<![\w:/.])/?" + re.escape(root.lstrip("/")) + "/")
    return pattern.sub("", text)


def requoted(note: str, outputs: list[tuple[str, str]]) -> str:
    """
    A note with every block of at least REQUOTE_MIN_LINES lines (and REQUOTE_MIN_CHARS characters) that is a verbatim
    piece of one of `outputs` ((tool name, text) of the tool results right above the note) replaced by one pointer line.
    A block's first line may be a cut piece of a line (an excerpt that starts mid-line): it still has to be inside it.
    """
    sources = [(name, text) for name, text in outputs if text and name not in REWRITTEN_OUTPUTS]
    if not note or not sources:
        return note
    lines = note.split("\n")
    out: list[str] = []
    index = 0
    while index < len(lines):
        best_end, best_tool = index, ""
        for name, text in sources:
            end = index
            while end < len(lines) and "\n".join(lines[index:end + 1]) in text:
                end += 1
            if end > best_end:
                best_end, best_tool = end, name
        block = "\n".join(lines[index:best_end])
        if best_end - index >= REQUOTE_MIN_LINES and len(block) >= REQUOTE_MIN_CHARS:
            out.append(REQUOTE_POINTER.format(lines=best_end - index, tool=best_tool))
            index = best_end
            continue
        out.append(lines[index])
        index += 1
    return "\n".join(out)


def diet_note(note: str, outputs: list[tuple[str, str]], root: str = "") -> str:
    """The note as the diet sends it: quotes of the step's tool results pointed to, the project root dropped."""
    return relative_paths(requoted(note, outputs), root)


def coding_system(text: str) -> str:
    """A recorded coding system prompt as the diet builds it (the replay; the engine builds it directly): the general
    '## Working method' section replaced by CODING_SANDBOX, when the coding method that replaces it is there."""
    from engine.agents.prompts.prompts import CODING_SANDBOX

    start = text.find("## Working method\n")
    if start < 0 or "## Coding mode" not in text:
        return text
    end = text.find("\n\n## ", start)
    return text[:start] + CODING_SANDBOX + (text[end:] if end >= 0 else "")


# --------------------------------------------------------------------------- #
# The setting
# --------------------------------------------------------------------------- #

def wanted(agent_settings, model) -> bool:
    """agent.prompt_diet for a model: auto = size class small. agent_settings: the agent settings (the model's
    override applied); never raises."""
    try:
        from engine.llm.catalogue.model_profile import on_for_size
        return on_for_size(agent_settings, SETTING, model, "off")
    except Exception:                                      # a help: off on any doubt
        return False


def wanted_for_turn(services: "SettingsView", coding_task: bool, model) -> bool:
    """The system prompt's switch for a turn (PromptContext.prompt_diet): coding turns only."""
    if not coding_task:
        return False
    from engine.agents.strategy.strategy_overrides import agent_of
    return wanted(agent_of(services.settings), model)


@dataclass
class _TurnState:
    mark: int = 0                                          # tool results already seen by a flush
    root: str = ""
    cut_chars: int = 0
    cuts: list[str] = field(default_factory=list)


def _state(loop) -> _TurnState | None:
    """The turn's state when the setting is on for its coding turn (decided once per loop); None when off."""
    cached = loop.__dict__.get("_prompt_diet") if hasattr(loop, "__dict__") else None
    if cached is not None:
        return cached or None
    state: _TurnState | bool = False
    config = getattr(loop, "_config", None)
    try:
        if config is not None and getattr(config, "coding", False):
            from engine.agents.strategy.strategy_overrides import agent_of
            settings = getattr(getattr(loop, "_services", None), "settings", None)
            if wanted(agent_of(settings), getattr(config, "model", None)):
                root = getattr(getattr(loop, "_ctx", None), "project_root", None)
                state = _TurnState(root=str(root) if root else "")
    except Exception as exc:                               # a help: off on any doubt
        logger.debug("prompt_diet not read: %s", exc)
    try:
        loop._prompt_diet = state
    except Exception:
        pass
    return state or None


def on(loop) -> bool:
    return _state(loop) is not None


def notes(loop, pending: list[str]) -> list[str]:
    """The step's pending notes as the diet sends them (unchanged when the setting is off). Called once per step
    boundary, before the notes are kept in the transcript: what is kept is what every later request sends."""
    state = _state(loop)
    if state is None or not pending:
        return pending
    outputs = list(getattr(loop, "tool_outputs", None) or [])
    log = list(getattr(loop, "tool_log", None) or [])
    names = [str(entry[0]) for entry in log] if len(log) == len(outputs) else ["tool"] * len(outputs)
    step = [(names[i], str(outputs[i] or "")) for i in range(min(state.mark, len(outputs)), len(outputs))]
    state.mark = len(outputs)
    out: list[str] = []
    for note in pending:
        try:
            dieted = diet_note(note, step, state.root)
        except Exception as exc:                           # a help: the note as it was
            logger.debug("prompt_diet note kept as it was: %s", exc)
            dieted = note
        if dieted != note:
            state.cut_chars += len(note) - len(dieted)
            trace = getattr(loop, "_trace", None)
            if trace is not None:
                trace.event("prompt_diet", f"note {note[:40]!r}: {len(note) - len(dieted)} characters cut",
                            problem=False)
        out.append(dieted)
    return out


__all__ = ["coding_system", "diet_note", "drop_pytest_noise", "notes", "on", "relative_paths", "requoted", "wanted",
           "wanted_for_turn"]
