"""Resuming an interrupted turn from its saved task state."""

from __future__ import annotations



from engine.agents.runs.task_store.common import MAX_SIDE_EFFECTS, keys_of, logger
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.agents.runs.task_store.recorder import TaskRecorder


# --------------------------------------------------------------------------- #
# Resume: note for the model and restoring the loop
# --------------------------------------------------------------------------- #

RESUME_HEADER = "[Saved task state of the interrupted turn: continue from it, do not start over]"


def resume_section(saved: dict | None, header: str = RESUME_HEADER) -> str:
    """Text added to the resume note: what the agent knew when the turn was cut (also the fresh-restart summary)."""
    if not saved:
        return ""
    state = saved.get("state") or {}
    lines = ["", header]
    requirements = (state.get("requirements") or {}).get("items") or []
    if requirements:
        lines.append("Requirements checklist:")
        lines += [f"{item.get('id')}. {item.get('text')} [{item.get('status') or 'pending'}]" for item in requirements]
    if state.get("ledger"):                       # agent.task_ledger: whole (its must-keep entries are never cut)
        from engine.coding.turn.task_ledger import TaskLedger
        lines.append(TaskLedger.from_state(state["ledger"]).render())
    debug = state.get("debug") or {}
    if debug.get("active"):
        lines.append(f"Debugging protocol: stage '{debug.get('stage')}'"
                     + (f"; failure: {str(debug.get('failure')).strip().splitlines()[-1][:200]}" if debug.get("failure") else "")
                     + (f"; reproduced with: {debug.get('reproduction')}" if debug.get("reproduction") else ""))
        if debug.get("hypotheses"):
            lines += [f"  hypothesis: {h}" for h in debug["hypotheses"]]
        if debug.get("instrumentation"):
            lines.append("  instrumentation (DEBUG lines) still in: " + ", ".join(sorted(debug["instrumentation"])))
    attempts = (state.get("attempts") or {}).get("attempts") or []
    if attempts:
        from engine.agents.strategy.attempts import AttemptsLog
        lines.append("Attempts so far:\n" + AttemptsLog.from_state(state["attempts"]).attempts_text())
    summaries = (state.get("compaction") or {}).get("summaries") or []
    if summaries:
        lines.append("Task-state summary you wrote before older messages were removed:\n" + summaries[-1])
    todos = state.get("todos") or []
    if todos:
        lines.append("Todo list: " + "; ".join(f"[{t.get('status')}] {t.get('text')}" for t in todos[:15]))
    if state.get("files_changed"):
        lines.append("Files changed so far: " + ", ".join(state["files_changed"][:20]))
    verification = (state.get("verification") or {}).get("summary") or {}
    if verification.get("tests_status"):
        lines.append(f"Tests at the interruption: {verification['tests_status']}")
    effects = state.get("side_effects") or []
    if effects:
        lines.append("Actions with side effects ALREADY DONE before the interruption (do NOT repeat them; check their "
                     "result if needed):")
        lines += [f"- {e.get('tool')} {e.get('arguments')} -> {'OK' if e.get('ok') else 'FAILED'}: "
                  f"{' '.join(str(e.get('result') or '').split())[:160]}" for e in effects]
    pending = state.get("pending_side_effects") or []
    if pending:
        lines.append("Actions with side effects that were RUNNING when CarlEgid stopped (outcome unknown: check their "
                     "effect before repeating them):")
        lines += [f"- {e.get('tool')} {e.get('arguments')} (started {str(e.get('started_at') or '')[:19]})"
                  for e in pending if isinstance(e, dict)]
    last = state.get("last_tool") or {}
    if last.get("name") and not any(e.get("tool") == last.get("name") and e.get("arguments") == last.get("arguments")
                                    for e in effects):
        lines.append(f"Last tool call: {last.get('name')} {last.get('arguments')} -> "
                     f"{'OK' if last.get('ok') else 'failed or interrupted'}")
    return "\n".join(lines) if len(lines) > 2 else ""


def restore_into_loop(loop, saved: dict | None, recorder: TaskRecorder | None = None) -> list[str]:
    """
    The resume turn starts from the saved state: requirements (with statuses), attempts log, debug stage and
    hypotheses, todo list; the completed side effects are remembered so an exact repeat needs confirmation.
    Returns the names of the restored parts. Never raises.
    """
    if not saved:
        return []
    state = saved.get("state") or {}
    restored = []
    try:
        if state.get("requirements") and getattr(loop, "requirements", None) is None:
            from engine.agents.modes.requirements import RequirementSet
            requirements = RequirementSet.from_state(state["requirements"])
            if requirements:
                loop.requirements = requirements
                restored.append("requirements")
        intent_enabled = getattr(loop, "intent_enabled", None)
        if state.get("intent") and getattr(loop, "intent", None) is None and callable(intent_enabled) and intent_enabled():
            from engine.agents.intent import IntentContract
            loop.intent = IntentContract.from_state(state["intent"], getattr(loop, "requirements", None))
            restored.append("intent")
        if state.get("attempts") and getattr(loop, "attempts", None) is not None:
            from engine.agents.strategy.attempts import AttemptsLog
            loop.attempts = AttemptsLog.from_state(state["attempts"])
            restored.append("attempts")
        debug = state.get("debug") or {}
        session = getattr(loop, "debug", None)
        if debug.get("active") and session is not None:
            session.protocol.restore(debug)
            session.card_due = True
            restored.append("debug")
        if state.get("ledger") and getattr(loop, "task_ledger", None) is not None:
            from engine.coding.turn.task_ledger import TaskLedger
            loop.task_ledger.absorb(TaskLedger.from_state(state["ledger"]))
            restored.append("ledger")
        if state.get("debug_board") and getattr(loop, "debug_board", None) is None and debug.get("active"):
            from engine.agents.modes.debug_experiments import DebugBoard
            loop.debug_board = DebugBoard.from_state(state["debug_board"])
            restored.append("debug_board")
        if state.get("todos"):
            from engine.agents.review.todos import TODO_STORE, TodoItem
            conversation_id = getattr(getattr(loop, "_ctx", None), "conversation_id", "")
            if conversation_id and not TODO_STORE.board(conversation_id).items:
                TODO_STORE.update(conversation_id, [TodoItem(str(t.get("id")), str(t.get("text")), str(t.get("status")))
                                                    for t in state["todos"] if isinstance(t, dict)])
                restored.append("todos")
        file_reads = getattr(recorder, "file_reads", None)
        if state.get("files_seen") and file_reads is not None:
            # The files read or written before the crash, still unchanged: editable again without a re-read
            if file_reads.restore(recorder.conversation_id, state["files_seen"]):
                restored.append("files_seen")
        done = {e["signature"]: e for e in state.get("side_effects") or [] if isinstance(e, dict) and e.get("signature")}
        loop.completed_actions = done
        # Calls running at the crash: their outcome is unknown, an identical call asks again (agent_loop)
        done_keys = keys_of(done)                 # spelled differently, done all the same (action_key)
        loop.unknown_outcome_actions = {e["signature"]: e for e in state.get("pending_side_effects") or []
                                        if isinstance(e, dict) and e.get("signature") and e["signature"] not in done
                                        and not (e.get("key") and e["key"] in done_keys)}
        if recorder is not None:
            recorder.completed_actions = done
            # Carried into THIS run's durable state: a second crash must still know what the first run did
            effects = [e for e in state.get("side_effects") or [] if isinstance(e, dict)]
            if effects:
                recorder.side_effects = effects[-MAX_SIDE_EFFECTS:]
                recorder._extra["side_effects"] = list(recorder.side_effects)
            for index, entry in enumerate(loop.unknown_outcome_actions.values()):
                recorder.pending_side_effects[f"resumed-{index}-{entry['signature']}"] = entry   # still unknown
            if recorder.pending_side_effects:
                recorder._extra["pending_side_effects"] = list(recorder.pending_side_effects.values())
            if state.get("compaction"):
                recorder.compactions = list(state["compaction"].get("summaries") or [])[-3:]
                recorder._extra["compaction"] = {"summaries": list(recorder.compactions),
                                                 "count": len(recorder.compactions)}
            if restored:
                recorder.decision("resume", "state restored: " + ", ".join(restored), parts=restored)
    except Exception as exc:
        logger.warning("Saved task state not restored: %s", exc)
    return restored
