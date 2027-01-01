"""Registry of the debug session of each chat (the start_debugging tool reads it) and the hooks of the agent loop."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path

from engine.core.service_views import SettingsView
from engine.agents.modes.edits import changed_paths, is_file_change
from engine.coding.analysis.failing_test_reproduced import is_probe_file

from engine.agents.modes.debug_mode.detection import (
    ACTIVITY_PHASE, HYPOTHESIZE, INSTRUMENT, MAX_TRACKED_CHATS, REGISTRY_ATTRIBUTE, REPRODUCE, RUN_TOOLS, STAGES,
    TEST_FILE, TODO_PREFIX, edit_added_lines, is_bug_task, logger, unified_diff,
)
from engine.agents.modes.debug_mode.protocol import DebugProtocol, PROTOCOL_NOTE
from engine.agents.modes.debug_mode.same_behaviour import edit_observes_only


# --------------------------------------------------------------------------- #
# Registry: the session of the current turn of each chat (the start_debugging tool reads it)
# --------------------------------------------------------------------------- #

@dataclass
class DebugSession:
    """The protocol of one turn plus what the hooks need from the loop."""
    protocol: DebugProtocol
    conversation_id: str
    scratch_roots: tuple[Path, ...] = ()                 # probe scripts here are instrumentation, not fixes
    card_due: bool = False

    @property
    def active(self) -> bool:
        return self.protocol.active


def _registry(services: SettingsView) -> dict[str, DebugSession]:
    registry = getattr(services, REGISTRY_ATTRIBUTE, None)
    if registry is None:
        registry = {}
        try:
            setattr(services, REGISTRY_ATTRIBUTE, registry)
        except AttributeError:
            pass
    return registry


def session_for(context) -> DebugSession | None:
    services = getattr(context, "services", None)
    if services is None:
        return None
    return _registry(services).get(getattr(context, "conversation_id", ""))


def _request_text(loop) -> str:
    transcript = loop._transcript
    task = getattr(transcript, "_task", None)
    if isinstance(task, str):
        return task
    try:
        messages = loop._services.conversations.list_messages(loop._ctx.conversation_id)
    except Exception:
        return ""
    last_user = next((m for m in reversed(messages) if m.get("role") == "user"), None)
    return str((last_user or {}).get("content") or "")


def create_session(loop) -> DebugSession | None:
    """
    A session for every main-agent loop outside plan mode (inactive and free unless the request is a bug task
    in coding mode, or the model calls start_debugging). None for specialists and plan turns.
    """
    config, context = loop._config, loop._ctx
    try:
        if not config.stream_to_user or getattr(context, "plan_mode", False):
            return None
        session = DebugSession(DebugProtocol(), context.conversation_id)
        try:
            workspace = Path(context.workspace).resolve()
            # With an open project the whole chat folder is scratch; without one the code lives in the chat
            # folder, so only its scripts/ folder is
            session.scratch_roots = (workspace,) if context.project_root else (workspace / "scripts",)
        except Exception:
            session.scratch_roots = ()
        registry = _registry(loop._services)
        registry.pop(context.conversation_id, None)          # most recent chat last
        registry[context.conversation_id] = session
        while len(registry) > MAX_TRACKED_CHATS:
            registry.pop(next(iter(registry)))
        if config.coding and getattr(context, "effort", "normal") != "fast":
            text = _request_text(loop)
            if is_bug_task(text):
                activate(loop, session, text)
        return session
    except Exception as exc:                              # debugging help must never break a turn
        logger.warning("Debug session not created: %s", exc)
        return None


def activate(loop_or_none, session: DebugSession, symptom: str = "") -> bool:
    """Turns the protocol on (protocol note for the next step, activity, todo card). True when it was off."""
    if not session.protocol.activate(symptom):
        return False
    if loop_or_none is not None:
        loop_or_none.add_note(PROTOCOL_NOTE)
    session.card_due = True
    report_activity(session)
    return True


def report_activity(session: DebugSession) -> None:
    from engine.agents.runs import activity

    detail, index = session.protocol.activity_detail()
    activity.report(ACTIVITY_PHASE, detail, progress=(index, len(STAGES)), label=detail)


def todos_card_for(session: DebugSession) -> dict:
    """Merges the debug items into the chat's todo board (the model's own items stay) and returns the card."""
    from engine.agents.review.todos import TODO_STORE, todos_card

    board = TODO_STORE.board(session.conversation_id)
    previous_flag = board.updated_in_turn
    own = [item for item in board.items if not item.id.startswith(TODO_PREFIX)]
    board = TODO_STORE.update(session.conversation_id, own + session.protocol.todo_items())
    board.updated_in_turn = previous_flag     # the debug items alone never trigger the end-of-turn todo reminder
    return todos_card(session.conversation_id, board)


def _is_scratch(session: DebugSession, path: Path) -> bool:
    return any(path.resolve().is_relative_to(root) for root in session.scratch_roots)


def _call_label(call: dict) -> str:
    arguments = call.get("arguments") or {}
    for key in ("command", "path", "target", "code"):
        value = arguments.get(key)
        if value:
            text = " ".join(str(value).split())
            return f"{call['name']}: {text[:120]}"
    return call["name"]


# --------------------------------------------------------------------------- #
# Hooks
# --------------------------------------------------------------------------- #

def observe_text(loop, content: str) -> None:
    session: DebugSession | None = getattr(loop, "debug", None)
    if session is None or not session.active or not content:
        return
    try:
        for note in session.protocol.observe_text(content):
            loop.add_note(note)
        _after_change(session)
    except Exception as exc:
        logger.warning("Debug protocol (text) failed: %s", exc)


def observe(loop, call: dict, result) -> None:
    """Tool call of the main agent: reproduction, instrumentation, fix, verification. Adds the card when due."""
    session: DebugSession | None = getattr(loop, "debug", None)
    if session is None or not session.active:
        return
    try:
        protocol, name = session.protocol, call["name"]
        reproducing = protocol.stage == REPRODUCE
        notes: list[str] = []
        invalid_reproduction = False
        if protocol.repro is not None:                    # reproduction test first (engine/coding/analysis/reproduction.py)
            from engine.coding.analysis import reproduction
            notes, invalid_reproduction = reproduction.observe(loop, call, result)
        if name in RUN_TOOLS and not invalid_reproduction:
            if name in ("run_python", "python_session") and protocol.stage in (HYPOTHESIZE, INSTRUMENT):
                protocol.observe_probe()
            notes += protocol.observe_run(name, _call_label(call), bool(result.ok), str(result.output or ""))
        elif name == "trace_execution":
            target = " ".join(str((call.get("arguments") or {}).get("target") or "").split())
            notes += protocol.observe_trace(f"trace_execution: {target[:160]}", bool(result.ok), str(getattr(result, "trace_outcome", "")),
                                            bool(getattr(result, "trace_failed", False)), str(result.output or ""))
        elif name == "git_bisect":
            protocol.observe_probe()
        elif is_file_change(name, result):               # edit tools, replace_symbol, refactor
            from engine.coding.workspace.paths import resolve_code_path
            arguments = call.get("arguments") or {}
            for raw in changed_paths(name, arguments, result)[:20]:
                path = resolve_code_path(str(raw), loop._ctx)
                created = str(result.output or "").startswith("File created")
                probe = is_probe_file(loop, path, created, bool(TEST_FILE.search(str(path))))
                notes += protocol.observe_edit(_display(loop, path), edit_added_lines(name, arguments, result),
                                               scratch=probe or _is_scratch(session, path),
                                               observes=edit_observes_only(name, arguments, result))
        if reproducing and protocol.stage != REPRODUCE:
            # the run the protocol asked for showed the failure: progress, though the call "failed" (night trial
            # 2026-12-20, v2/03: the red reproduction counted towards the stuck limit and brought the step-back note
            # one step early, right after the probe that showed the cause)
            loop._step_progress = True
        for note in notes:
            loop.add_note(note)
        due = _after_change(session) or session.card_due
        if due and name != "start_debugging":           # start_debugging returns its own card
            result.cards = list(result.cards or []) + [todos_card_for(session)]
            session.card_due = False
    except Exception as exc:
        logger.warning("Debug protocol (tool call) failed: %s", exc)


def _after_change(session: DebugSession) -> bool:
    """Stage changed: activity line updated; True when a new todo card is due."""
    if not session.protocol.changed:
        return False
    session.protocol.changed = False
    report_activity(session)
    return True


def _display(loop, path: Path) -> str:
    try:
        from engine.coding.workspace.paths import display_path
        return str(display_path(path, loop._ctx))
    except Exception:
        return str(path)


def turn_diff(loop) -> tuple[str, dict[str, list[str]]]:
    """
    Diff of the files changed in the turn (restore points: original vs current), and the recorded
    instrumentation lines still present in the files (fallback when there are no restore points).
    """
    session: DebugSession | None = getattr(loop, "debug", None)
    services, context = loop._services, loop._ctx
    parts: list[str] = []
    checkpoints = getattr(services, "checkpoints", None)
    if checkpoints is not None:
        try:
            for path, original in checkpoints.turn_changes(context.conversation_id):
                if session is not None and _is_scratch(session, Path(path)):
                    continue
                try:
                    current = Path(path).read_text(encoding="utf-8", errors="replace") if Path(path).exists() else ""
                except OSError:
                    continue
                parts.append(unified_diff(_display(loop, Path(path)), original, current))
        except Exception as exc:
            logger.warning("Turn diff not available for the debug cleanup: %s", exc)
    present: dict[str, list[str]] = {}
    if session is not None:
        from engine.coding.workspace.paths import resolve_code_path
        for shown, lines in session.protocol.instrumentation.items():
            try:
                text = resolve_code_path(shown, context).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            current = {line.strip() for line in text.splitlines()}
            still = sorted(line for line in lines if line in current)
            if still:
                present[shown] = still
    return "".join(parts), present


async def turn_end_gate(loop) -> bool:
    """True = a debugging note was given (unverified fix or leftover instrumentation): the model goes on."""
    session: DebugSession | None = getattr(loop, "debug", None)
    if session is None or not session.active:
        return False
    try:
        if not session.protocol.fixed_files and not session.protocol.instrumentation:
            return False                                  # nothing changed in the project: nothing to check
        if session.protocol.repro is not None:            # confirmed reproduction test not run after the fix
            from engine.coding.analysis.reproduction import end_note
            note = end_note(session, loop)
            if note:
                loop.add_note(note)
                return True
        diff_text, present = await asyncio.to_thread(turn_diff, loop)   # file reads off the loop (review 2026-10-29)
        note = session.protocol.end_check(diff_text, present)
        _after_change(session)
        if note:
            loop.add_note(note)
            return True
    except Exception as exc:
        logger.warning("Debug cleanup check failed: %s", exc)
    return False
