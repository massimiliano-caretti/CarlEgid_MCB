"""
Requested properties checked on every deliverable (EV-1: EV26-13 + EV26-14 + EV26-25; agent.deliverable_checks, off).

At the end of a turn that is not coding and made a result (a file of a deliverable kind, or an AppliCE), the
properties the request asked for (engine/agents/intent/properties.py) are checked against what the results actually
hold (engine/agents/review/deliverable_probes.py), each one ending:

  passed        a result shows it (a requested or recomputed total, the part, the length, the size, the format)
  failed        a result shows something else, or no result has it (a missing part): the deliverable is "partial"
  unverified    nothing could tell (no reader, an unreadable file, nothing to compare a value with): the reason
  inapplicable  no result of a kind it applies to was asked ("summarise this 30 minute video" in a document)

The expected total of a table comes from the INPUT data (attached or named in the request), recomputed here, never
from the result. The statuses go into the delivery report (engine/agents/review/delivery.py: goal.properties and
goal.outcome, then the one delivery state the web interface, VS Code and the terminal show,
engine/coding/verification/delivery_state.py); a partial result gets one line under the answer, so it never reads
as complete. No model call: plain chat, read-only questions and any turn without a result never reach this module
(the gate is in the finalize phase, a setting and a list test).

    after_turn(services, turn) -> the final text (one line added when partial)
"""

from __future__ import annotations

import asyncio
import logging
import re
from pathlib import Path
from typing import Any

from engine.agents.intent.properties import (APPLICE, AT_LEAST, AT_MOST, AUDIO, COUNT, DOCUMENT, DURATION, FAILED,
                                             FORMAT, FORMATS, IMAGE, INAPPLICABLE, MODEL3D, PARTIAL, PASSED, SECTION,
                                             TABLE, TOTAL, UNVERIFIED, VIDEO, Property, PropertySet,
                                             requested_properties)
from engine.agents.review import deliverable_probes as probes
from engine.core.i18n import localized, msg
from engine.core.service_views import ConversationStorage

logger = logging.getLogger(__name__)

ARTIFACT_TOOLS = frozenset({"artifact_publish"})
INPUT_TABLE = re.compile(r"(?<![\w/.~-])((?:~|/)?[\w./~ -]*?[\w-]+\.(?:csv|tsv|xlsx|xlsm))\b", re.IGNORECASE)
MAX_INPUTS = 4
MAX_OUTPUTS = 24
ANSWER_ITEMS = 4
TOTAL_TOLERANCE = 0.005
CARRIERS = {TOTAL: (TABLE, DOCUMENT, APPLICE), SECTION: (DOCUMENT, TABLE, APPLICE), DURATION: (AUDIO, VIDEO)}
COUNT_CARRIERS = {"rows": (TABLE, DOCUMENT, APPLICE), "columns": (TABLE, DOCUMENT, APPLICE),
                  "pages": (DOCUMENT,), "slides": (DOCUMENT,), "sections": (DOCUMENT, APPLICE)}

Finding = tuple[str, Any, Any]                   # (match | mismatch | absent | unreadable, deliverable, found / reason)


# --------------------------------------------------------------------------- #
# The turn's inputs and AppliCE
# --------------------------------------------------------------------------- #

def _roots(services: ConversationStorage, turn: Any) -> list[Path]:
    context = turn.tool_context
    roots = [getattr(context, "project_root", None), getattr(context, "code_root", None)]
    try:
        roots.append(services.files.conversation_dir(turn.conversation_id))
    except Exception:                                 # no chat folder yet
        pass
    return [Path(root) for root in roots if root]


def input_tables(services: ConversationStorage, turn: Any, outputs: set[str]) -> list[Path]:
    """The tables the request gives: its attachments and the file names it writes (found in the project or the chat
    folder), never one of the turn's own results."""
    found: list[Path] = []
    for file_id in getattr(turn.request, "attachment_ids", None) or []:
        info = services.files.get(file_id) or {}
        if info.get("path"):
            found.append(Path(info["path"]))
    roots = _roots(services, turn)
    for match in INPUT_TABLE.findall(turn.user_text or ""):
        words = match.strip().split(" ")              # "From orders.csv": the longest tail that is a file wins
        paths: list[Path] = []
        for start in range(len(words)):
            name = " ".join(words[start:])
            candidate = Path(name).expanduser()
            paths += [candidate] if candidate.is_absolute() else [root / name for root in roots]
        found += [path for path in paths if path.is_file()][:1]
    unique, seen = [], set()
    for path in found:
        key = str(path.resolve()) if path.exists() else str(path)
        if key not in seen and key not in outputs and path.suffix.lower() in probes.TABLE_SUFFIXES:
            seen.add(key)
            unique.append(path)
    return unique[:MAX_INPUTS]


def _applices(services: ConversationStorage, conversation_id: str) -> list[probes.Deliverable]:
    """The AppliCE this turn published: their entry file read from the store (after the turn's request)."""
    from engine.storage.conversation_store.turn_snapshot import chat_messages

    store = getattr(services, "artifacts", None)
    if store is None:
        return []
    messages = list(chat_messages(services, conversation_id))
    start = max((index for index, message in enumerate(messages) if message.get("role") == "user"), default=-1)
    found, seen = [], set()
    for message in messages[start + 1:]:
        for card in message.get("attachments") or []:
            if not isinstance(card, dict) or card.get("kind") != "artifact" or card.get("id") in seen:
                continue
            seen.add(card.get("id"))
            try:
                manifest = store.manifest(card["id"], int(card.get("version") or 0))
                entry = next((name for name in ("index.html", "index.md") if name in manifest),
                             next((name for name in manifest if name.endswith((".html", ".md", ".jsx"))), ""))
                if entry:
                    data, _ = store.read_file(card["id"], int(card.get("version") or 0), entry)
                    found.append(probes.applice(str(card.get("title") or ""), entry,
                                                data.decode("utf-8", errors="replace")))
            except Exception as exc:                  # an AppliCE gone meanwhile: nothing to check there
                logger.debug("AppliCE %s not read for its properties: %s", card.get("id"), exc)
    return found


# --------------------------------------------------------------------------- #
# Values as shown in the evidence (symbols only: no word to translate)
# --------------------------------------------------------------------------- #

def _num(value: float) -> str:
    return f"{value:.2f}".rstrip("0").rstrip(".") if value != int(value) else str(int(value))


def _bounded(item: Property, text: str) -> str:
    return {AT_LEAST: "≥ ", AT_MOST: "≤ "}.get(item.bound, "") + text


def _sides(values: tuple[float, ...], unit: str) -> str:
    return " × ".join(_num(value) for value in values) + f" {unit}"


def _within(item: Property, found: float, expected: float, tolerance: float) -> bool:
    if item.bound == AT_LEAST:
        return found >= expected - tolerance
    if item.bound == AT_MOST:
        return found <= expected + tolerance
    return abs(found - expected) <= tolerance


# --------------------------------------------------------------------------- #
# One property against the results
# --------------------------------------------------------------------------- #

def _probe(item: Property, result: probes.Deliverable, outputs: list[probes.Deliverable],
           expected: float | None) -> Finding:
    """What one result says about one property."""
    try:
        if item.kind == TOTAL:
            found = probes.shown_total(result)
            if found is None:
                return "absent", result, ""
            if expected is None:
                return "unknown", result, _num(found)
            same = abs(found - expected) <= max(TOTAL_TOLERANCE, abs(expected) * 1e-9)
            return ("match" if same else "mismatch"), result, _num(found)
        if item.kind == COUNT:
            found = probes.count_of(result, item.unit)
            return ("match" if _within(item, found, item.expected or 0, 0) else "mismatch"), result, _num(found)
        if item.kind == SECTION:
            line = probes.has_part(result, item.name, outputs)
            return ("match", result, line) if line else ("absent", result, "")
        if item.kind == DURATION:
            found = probes.seconds_of(result)
            expected = item.expected or 0
            tolerance = max(1.0, 0.1 * expected) if item.bound not in (AT_LEAST, AT_MOST) else 0.05
            return ("match" if _within(item, found, expected, tolerance) else "mismatch"), result, f"{_num(found)} s"
        found_sides = probes.size_mm(result) if item.unit == "mm" else probes.pixels_of(result)
        if item.bound in (AT_LEAST, AT_MOST):
            same = _within(item, found_sides[0], item.values[0], max(0.5, 0.02 * item.values[0]) if item.unit == "mm" else 1)
        else:
            same = len(found_sides) >= len(item.values) and all(
                abs(side - wanted) <= (max(0.5, 0.02 * wanted) if item.unit == "mm" else 1)
                for side, wanted in zip(found_sides, item.values))
        return ("match" if same else "mismatch"), result, _sides(found_sides, item.unit)
    except probes.Unreadable as unreadable:
        return "unreadable", result, unreadable.reason
    except Exception as exc:                          # a probe that breaks never decides: not verified
        logger.debug("Deliverable probe %s on %s failed: %s", item.kind, result.name, exc)
        return "unreadable", result, msg("{file} could not be read", file=result.name)


def _expected_text(item: Property, expected: float | None, how: str) -> str:
    if item.kind == TOTAL:
        return _num(expected or 0) + (f" ({how})" if how else "")
    if item.kind == COUNT:
        return _bounded(item, _num(item.expected or 0))
    if item.kind == DURATION:
        return _bounded(item, f"{_num(item.expected or 0)} s")
    return _bounded(item, _sides(item.values, item.unit))


def _decide(item: Property, findings: list[Finding], expected_text: str, no_expected: Any) -> None:
    """The status of a property from what every result said: a result showing another value fails it, one showing
    the asked value passes it, otherwise unreadable results leave it unverified and an absent value fails it."""
    by = {kind: [entry for entry in findings if entry[0] == kind] for kind in
          ("mismatch", "match", "unknown", "unreadable", "absent")}
    if by["mismatch"]:
        _, result, found = by["mismatch"][0]
        item.status, item.file = FAILED, result.name
        item.reason = msg("{file}: found {found}, expected {expected}", file=result.name, found=found,
                          expected=expected_text)
    elif by["match"]:
        _, result, found = by["match"][0]
        item.status, item.file = PASSED, result.name
        item.reason = msg("{file}: found {found}", file=result.name, found=found) if found else ""
    elif by["unknown"]:
        _, result, found = by["unknown"][0]
        item.status, item.file = UNVERIFIED, result.name
        item.reason = no_expected or msg("{file}: found {found}; nothing to compare it with (no number in the request, "
                                         "no input table)", file=result.name, found=found)
    elif by["unreadable"]:
        _, result, reason = by["unreadable"][0]
        item.status, item.file, item.reason = UNVERIFIED, result.name, reason
    else:
        result = findings[0][1]
        item.status, item.file = FAILED, result.name
        item.reason = msg("{file}: not found", file=result.name)


def _expected_total(item: Property, inputs: list[Path]) -> tuple[float | None, str, Any]:
    """(expected, how, why not): the request's own number first, else the first input table that says it."""
    if item.expected is not None:
        return item.expected, "", ""
    why: Any = ""
    for path in inputs:
        try:
            value, how = probes.expected_total(path)
            return value, f"{how}, {path.name}", ""
        except probes.Unreadable as unreadable:
            why = why or unreadable.reason
    return None, "", why


def evaluate(props: PropertySet, outputs: list[probes.Deliverable], names: list[str],
             inputs: list[Path]) -> PropertySet:
    """Every property's status against the results (reads files: call it off the event loop)."""
    for item in props.items:
        if item.kind == FORMAT:
            suffixes = FORMATS[item.name]
            made = next((name for name in names if Path(name).suffix.lower() in suffixes), "")
            item.status, item.file = (PASSED, made) if made else (FAILED, "")
            item.reason = msg("{file}: found {found}", file=made, found=item.name.upper()) if made else \
                msg("no file of this turn is a {format} file", format=item.name.upper())
            continue
        kinds = COUNT_CARRIERS.get(item.unit, ()) if item.kind == COUNT else CARRIERS.get(item.kind) or (
            (MODEL3D,) if item.unit == "mm" else (IMAGE, VIDEO))
        carriers = [result for result in outputs if result.kind in kinds]
        if not carriers:
            asked = props.asked & set(kinds)
            item.status = FAILED if asked else INAPPLICABLE
            item.reason = msg("no file of this turn can hold it") if asked else \
                msg("no result of a kind it applies to was asked")
            continue
        expected, how, why = _expected_total(item, inputs) if item.kind == TOTAL else (item.expected, "", "")
        findings = [_probe(item, result, outputs, expected) for result in carriers]
        _decide(item, findings, _expected_text(item, expected, how), why)
    return props


# --------------------------------------------------------------------------- #
# The turn
# --------------------------------------------------------------------------- #

def answer_line(props: PropertySet, language: str) -> str:
    """The line under the answer of a partial result (in the chat's language)."""
    items = "; ".join(f"{item.id} \"{item.words}\" ({localized(item.reason, language) if item.reason else ''})"
                      for item in props.failed()[:ANSWER_ITEMS])
    return localized(msg("Partial result, not complete: {items}.", items=items), language)


async def after_turn(services: ConversationStorage, turn: Any) -> str:
    """The properties of the turn's results checked (module docstring); never raises."""
    text = str(turn.final_text or "")
    try:
        props = requested_properties(turn.user_text)
        if not props:
            return text
        loop = turn.loop
        paths = [Path(str(info.get("path"))) for info in (getattr(loop, "produced_files", None) or [])[-MAX_OUTPUTS:]
                 if isinstance(info, dict) and info.get("path")]
        outputs = [found for found in (probes.deliverable(path) for path in paths) if found is not None]
        if any(name in ARTIFACT_TOOLS and ok for name, ok in getattr(loop, "tool_log", ()) or ()):
            outputs += await asyncio.to_thread(_applices, services, turn.conversation_id)
        inputs = input_tables(services, turn, {str(path.resolve()) for path in paths})
        await asyncio.to_thread(evaluate, props, outputs, [path.name for path in paths], inputs)
        if all(item.status == INAPPLICABLE for item in props.items):
            return text                                # nothing asked of these results: no card
        loop.deliverable_properties = props
        trace = getattr(loop, "trace", None) or getattr(loop, "_trace", None)
        if trace is not None:
            trace.event("deliverable_properties", ", ".join(f"{item.id} {item.kind} {item.status}"
                                                            for item in props.items), problem=bool(props.failed()))
        if props.outcome() == PARTIAL and text:
            return await _mark_partial(services, turn, props, text)
    except Exception as exc:                          # an extra check: the answer stays
        logger.warning("Requested properties not checked: %s", exc, exc_info=True)
    return text


async def _mark_partial(services: ConversationStorage, turn: Any, props: PropertySet, text: str) -> str:
    from engine.core import stream_events
    from engine.storage.conversation_store.turn_snapshot import chat_messages

    language = getattr(turn.tool_context, "language", "") or getattr(turn.request, "language", "") or ""
    marked = f"{text}\n\n{answer_line(props, language)}"
    messages = services.conversations.list_messages(turn.conversation_id)
    answer = next((m for m in reversed(messages) if m["role"] == "assistant" and not m.get("tool_calls")), None)
    if answer is None:
        return text
    services.conversations.set_text(answer["id"], marked)
    await turn.emit(stream_events.history(chat_messages(services, turn.conversation_id), full=True))
    return marked


__all__ = ["after_turn", "answer_line", "evaluate", "input_tables"]
