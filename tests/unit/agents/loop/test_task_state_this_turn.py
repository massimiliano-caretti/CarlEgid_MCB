"""
The task state built without a model at a turn's first compaction (live 2026-11-21, FACE_TAG): its tool log listed the
previous turn's writes and server start as this turn's commands, and the turn's initial analysis (an engine note in
user role) became "[the user said] ## Your initial analysis ...".
"""
from __future__ import annotations

from engine.agents.loop.common import ANALYSIS_TITLE
from engine.agents.loop.task_state_compactor import fallback_summary, turn_messages
from engine.agents.modes.requirements import NOTE_TITLE
from engine.agents.virtual_context import decisions
from engine.llm.context.context_builder import TURN_NOTE_LABEL


def call(tool, **arguments):
    return {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": tool, "arguments": arguments}}]}


def result(text="ok"):
    return {"role": "tool", "content": text}


MESSAGES = [
    {"role": "user", "content": "allora adesso lancia l'applicazione"},
    call("write_file", path="face_tag/gui_web/static/css/style.css"), result("File created"),
    call("shell_session", action="start", name="app"), result("Started in the background"),
    {"role": "assistant", "content": "L'applicazione è in esecuzione."},
    {"role": "user", "content": f"se è pronta lanciala, se no mostrami la todo list{TURN_NOTE_LABEL} time: now"},
    {"role": "user", "content": f"{ANALYSIS_TITLE}\n**ANALISI:** 1. Obiettivo: lanciare l'app"},
    {"role": "user", "content": f"{NOTE_TITLE}\n1. se è pronta lanciala"},
    call("read_file", path="progetto.md"), result("# FACE_TAG"),
]


def test_the_tool_log_is_the_current_turns():
    assert turn_messages(MESSAGES)[0]["content"].startswith("se è pronta")
    text = fallback_summary("se è pronta lanciala, se no mostrami la todo list", MESSAGES)
    assert "read_file(progetto.md) -> ok" in text
    assert "style.css" not in text and "shell_session" not in text
    unmarked = [m for m in MESSAGES if TURN_NOTE_LABEL not in str(m.get("content"))]
    assert turn_messages(unmarked) == unmarked                       # no marked request: every message, as before


def test_engine_notes_in_user_role_are_not_the_users_words():
    texts = [d.text for d in decisions.extract(MESSAGES) if d.kind == "user"]
    assert not any("initial analysis" in t or "Requirements of this request" in t or "ANALISI" in t for t in texts)
    assert any(t.startswith("allora adesso lancia") for t in texts)
