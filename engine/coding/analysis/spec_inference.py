"""
Specification inference before patching (SpecRover, ICSE 2025): on bug-fix coding turns, after the fault
localization (engine/coding/analysis/localization/), one cheap side question to the resident model writes the INTENDED
behaviour of the functions about to change, from what the project already says about them:

  - their signature and docstring (the first lines of the picked symbols);
  - the tests that call them (repository index test links, a few lines around each call);
  - the issue text (the request of the turn);
  - their callers (how the result is used: one line each).

The answer (a few bullets: inputs, expected result, edge cases, errors) is
  - appended as a step note for the fix (prompt-cache contract: a note, never an edit of earlier messages);
  - kept on the loop (loop.behaviour_spec) and handed to the independent reviewer (engine/agents/review/) as the
    yardstick the diff is judged against.

Skipped for trivial tasks (no localized symbol, a short request without a traceback), with agent.spec_inference
off, without a model able to answer, and for small models when it would cost too much (their localization model
steps already took more than half the budget). The question is bounded in time and characters; a failure or an
empty answer changes nothing.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from pathlib import Path
from typing import Any, Awaitable, Callable

from engine.core.service_views import SettingsView

logger = logging.getLogger(__name__)

Ask = Callable[[str, int], Awaitable[str]]

MAX_SYMBOLS = 3
SYMBOL_HEAD_LINES = 18              # signature + docstring + first lines of each function
MAX_TESTS = 3
TEST_CONTEXT_LINES = 4
MAX_CALLERS = 4
MAX_ISSUE_CHARS = 1500
MAX_MATERIAL_CHARS = 5000
ANSWER_TOKENS = 300
MAX_SPEC_CHARS = 1400
DEFAULT_MAX_S = 30.0
MIN_REQUEST_WORDS = 6
NOTE_TITLE = ("Intended behaviour (specification inferred before the fix from docstrings, tests, the issue and the "
              "callers). Make the fix satisfy it; if the code or the tests show it is wrong, say so:")

SPEC_REQUEST = """[Specification before the fix] Before anything is changed, write the INTENDED behaviour of the
function(s) below: what they should do when the bug is fixed, NOT how to fix them. Use the docstrings, the tests,
the issue and the callers shown here. Answer with at most 8 short bullets, one per line, each starting with "- ":
inputs and their valid ranges, the expected result, edge cases (empty, None, zero, boundaries), errors raised.
Say "(unclear)" for a point the material does not settle. No code, no tool calls, nothing else.

## Issue
{issue}

## Functions to change
{material}"""


def _setting(services: SettingsView, name: str, default: Any) -> Any:
    agent = getattr(getattr(services, "settings", None), "agent", None)
    value = getattr(agent, name, default) if agent is not None else default
    return default if value is None else value


def _read_lines(root: Path, relative: str) -> list[str]:
    try:
        return (root / relative).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []


def symbol_heads(root: Path, symbols) -> list[str]:
    """Signature, docstring and first lines of each symbol (numbered)."""
    blocks = []
    for symbol in symbols[:MAX_SYMBOLS]:
        lines = _read_lines(root, symbol.path)
        if not lines:
            continue
        start = max(1, int(symbol.start))
        end = min(len(lines), int(symbol.end), start + SYMBOL_HEAD_LINES - 1)
        if end < start:                                  # the file shrank since it was indexed: nothing to show
            continue
        body = "\n".join(f"{number:>5} | {lines[number - 1]}" for number in range(start, end + 1))
        more = "\n      | ..." if int(symbol.end) > end else ""
        blocks.append(f"### {symbol.path}:{start}-{symbol.end} ({symbol.name})\n{body}{more}")
    return blocks


def related_usage(root: Path, symbols) -> tuple[list[str], list[str]]:
    """(test snippets, caller lines) of the symbols from the repository index (empty without an index)."""
    try:
        from engine.coding import repo_index
        names = [symbol.name for symbol in symbols[:MAX_SYMBOLS]]
        context = repo_index.related_context(root, symbols=names, hops=1, limit=40)
    except Exception as exc:
        logger.debug("Spec inference: no index context: %s", exc)
        return [], []
    if context is None:
        return [], []
    tests: list[str] = []
    for item in context.of_kind("test")[:MAX_TESTS]:
        lines = _read_lines(root, item.path)
        if not lines:
            continue
        if item.line:
            start, end = max(1, item.line - TEST_CONTEXT_LINES), min(len(lines), item.line + TEST_CONTEXT_LINES)
        else:
            start, end = 1, min(len(lines), 2 * TEST_CONTEXT_LINES)
        snippet = "\n".join(f"{number:>5} | {lines[number - 1]}" for number in range(start, end + 1))
        tests.append(f"### {item.path}:{start}-{end} ({item.detail})\n{snippet}")
    callers: list[str] = []
    for item in context.of_kind("caller")[:MAX_CALLERS]:
        lines = _read_lines(root, item.path)
        text = lines[item.line - 1].strip() if item.line and item.line <= len(lines) else ""
        if text:
            callers.append(f"- {item.path}:{item.line} ({item.name}): {text[:160]}")
    return tests, callers


def material(root: Path, symbols) -> str:
    """The evidence about the functions to change, bounded."""
    heads = symbol_heads(root, symbols)
    if not heads:
        return ""
    tests, callers = related_usage(root, symbols)
    parts = ["\n\n".join(heads)]
    if tests:
        parts.append("## Tests that call them\n" + "\n\n".join(tests))
    if callers:
        parts.append("## Callers\n" + "\n".join(callers))
    text = "\n\n".join(parts)
    return text if len(text) <= MAX_MATERIAL_CHARS else text[:MAX_MATERIAL_CHARS].rsplit("\n", 1)[0] + "\n..."


def clean_spec(answer: str) -> str:
    """The bullets of the answer (thinking tags, code fences and chatter removed); "" when nothing usable."""
    text = re.sub(r"<think>.*?</think>", "", answer or "", flags=re.DOTALL)
    bullets = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith(("```", "#")):
            continue
        match = re.match(r"^(?:[-*•]|\d+[.)])\s+(.*)$", stripped)
        if match and match.group(1).strip():
            bullets.append(f"- {match.group(1).strip()}")
    spec = "\n".join(bullets[:8])
    return spec[:MAX_SPEC_CHARS].rsplit("\n", 1)[0] if len(spec) > MAX_SPEC_CHARS else spec


def is_bug_turn(request_text: str) -> bool:
    from engine.agents.modes.debug_mode import is_bug_task
    from engine.coding.verification.loop_hooks import BUG_REQUEST
    text = request_text or ""
    return is_bug_task(text) or bool(BUG_REQUEST.search(text))


def trivial(request_text: str, localization) -> bool:
    """Nothing to specify (no localized function) or a one-liner request without a traceback / failing test."""
    if localization is None or not getattr(localization, "symbols", None):
        return True
    words = len(re.findall(r"\w+", request_text or ""))
    return words < MIN_REQUEST_WORDS and not getattr(localization, "frames", None) \
        and not getattr(localization, "failing_tests", None)


def too_costly(model_profile, localization, max_s: float) -> bool:
    """Small models: skipped when their localization model steps already took more than half the budget."""
    from engine.coding.assist.model_profile import SMALL
    if getattr(model_profile, "size_class", "") != SMALL:
        return False
    if "model" not in (getattr(localization, "sources", None) or []):
        return True                                  # no measure of its speed and no model picks: not worth it
    return float(getattr(localization, "elapsed_s", 0.0) or 0.0) > max_s / 2


async def infer_spec(root: Path, request_text: str, symbols, ask: Ask, max_s: float = DEFAULT_MAX_S) -> str:
    """The specification text ("" when there is no material, the model fails or answers nothing usable)."""
    text = await asyncio.to_thread(material, root, symbols)
    if not text:
        return ""
    request = SPEC_REQUEST.format(issue=(request_text or "").strip()[:MAX_ISSUE_CHARS], material=text)
    try:
        answer = await asyncio.wait_for(ask(request, ANSWER_TOKENS), timeout=max(1.0, max_s))
    except asyncio.CancelledError:
        raise
    except asyncio.TimeoutError:
        logger.info("Spec inference: the model did not answer within %.0f s", max_s)
        return ""
    except Exception as exc:
        logger.warning("Spec inference side question failed: %s", exc)
        return ""
    return clean_spec(answer)


async def prepare(loop, request_text: str, localization) -> str:
    """
    Turn glue (after the localization note): infer the spec of a bug fix, append it as a step note and keep it on
    the loop for the reviewer. Returns the spec ("" when skipped). Never raises.
    """
    try:
        services, context = loop._services, loop._ctx
        if getattr(loop, "behaviour_spec", ""):
            return loop.behaviour_spec
        if not _setting(services, "spec_inference", True) or not is_bug_turn(request_text):
            return ""
        if trivial(request_text, localization) or not loop._config.model.has_tools:
            return ""
        from engine.agents.strategy import pre_step_budget
        if not pre_step_budget.allows_model(loop, "spec inference"):
            return ""
        max_s = float(_setting(services, "spec_inference_max_s", DEFAULT_MAX_S) or DEFAULT_MAX_S)
        from engine.coding.assist.model_profile import profile_of
        if too_costly(profile_of(loop._config.model, getattr(services.settings, "agent", None)), localization, max_s):
            logger.info("Spec inference skipped: too costly for this model")
            return ""
        from engine.agents.strategy import side_steps
        if not side_steps.should_run(loop, side_steps.SPEC):
            return ""
        from engine.core.i18n import msg
        await context.status(msg("Writing down the intended behaviour"))
        started = time.monotonic()
        spec = await infer_spec(Path(context.project_root), request_text, localization.symbols, loop._early_query, max_s)
        side_steps.record(loop, side_steps.SPEC, bool(spec))     # agent.side_step_learning
        trace = getattr(loop, "_trace", None)
        if trace is not None:
            trace.event("spec_inference", f"{len(spec.splitlines())} points in {time.monotonic() - started:.1f} s",
                        problem=False)
        if not spec:
            return ""
        loop.behaviour_spec = spec
        loop.add_note(f"{NOTE_TITLE}\n{spec}")
        recorder = getattr(loop, "task_recorder", None)
        if recorder is not None:
            recorder.set_part("behaviour_spec", spec)
        return spec
    except asyncio.CancelledError:
        raise
    except Exception as exc:                              # a help: never a reason to fail the turn
        logger.warning("Spec inference skipped: %s", exc, exc_info=True)
        return ""
