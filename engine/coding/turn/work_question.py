"""
A question about the work in a coding chat (agent.work_question_first; P2-10 scenario turns30, 2026-10-25): after a
coding turn, "Riassumi cosa hai cambiato" / "Quale file hai modificato di più?" / "why did you change X?" is a
question, not a new task. Measured live: the follow-up got the whole coding turn (pre-act phases, the failing test
re-run, the fix protocol) and the agent went on with the task for its full budget without answering. A work
question skips the pre-act phases (requirements, initial analysis, failing-test pre-fetch, localization), runs as a
read-only turn (the read-only tools of the Intent Contract's read-only turn, writing tools refused at run time) with
the steps of a fast turn, and gets one step note: answer from what was done. Measured: a note alone did not stop
qwen3-coder:30b from resuming the fix. No model call.

A message is a work question when it is short (one line, at most MAX_WORDS words), has a question cue (a question
mark or a question verb such as "riassumi" / "explain") together with a reference to the work done, and starts no
clause with a request to act ("correggi", "esegui", "fix", "run"...). Patterns are multilingual user-input data
(Italian and English, keep both when editing), matched on lower-cased text.
"""

from __future__ import annotations

import re

from engine.core.service_views import Scheduling

MAX_WORDS = 30
# Asking about what was done: the work, its files, its reasons, its state
ABOUT_WORK = re.compile(
    r"\b(?:riassumi|riepiloga|spiega(?:mi|ci)?|cosa hai|che cosa hai|quali? file|perch[eé] hai|come hai|"
    r"hai (?:gi[aà] )?(?:finito|modificato|cambiato|corretto|eseguito|scritto|aggiunto|tolto|rimosso|provato)|"
    r"a che punto|cosa manca|cosa resta|c'[eè] (?:un|qualche|ancora)|ci sono|quanto [eè]|"
    r"quante? (?:righe|file|test)|"
    r"(?:che|i|il|la|le|gli) \w+ (?:che )?hai (?:usato|scritto|scelto|messo)|"
    r"summari[sz]e|recap|explain|what (?:did|have) you|which files?|why did you|how did you|"
    r"did you (?:finish|change|modify|run|fix|test|add|remove)|have you (?:finished|changed|run|fixed|tested)|"
    r"where are you|what(?:'s| is) (?:left|missing)|is there (?:a|any)|are there|how (?:many|much)|"
    r"(?:the \w+ )?you (?:used|wrote|chose))\b")
QUESTION_VERB = re.compile(r"^\s*(?:riassumi|riepiloga|spiega(?:mi|ci)?|summari[sz]e|recap|explain)\b")
# A clause that starts with a request to act: a task, not a question
ACT = re.compile(
    r"(?:^|[.;:!?]\s*|\b(?:e|poi|quindi|and|then|so)\s+)(?:correggi|sistema|aggiungi|modifica|cambia|rimuovi|"
    r"elimina|implementa|scrivi|crea|esegui|lancia|rilancia|rinomina|sposta|aggiorna|installa|fai|prova|"
    r"fix|add|change|remove|delete|implement|write|create|run|rerun|rename|move|update|install|make|try|refactor)\b")
# The tools of a work question: reading the code and its git state. Measured (the bench's 4 follow-ups): with the whole
# read-only set qwen3-coder:30b spent the turn on update_todos (12 calls) and editor_context (6) instead of answering
TOOLS = frozenset({"read_file", "search_code", "find_files", "list_directory", "file_outline", "code_navigation",
                   "git_status", "git_diff", "think"})
NOTE = ("[The person asks a QUESTION about the work so far: answer it directly and briefly, in their language, "
        "from what you already did in this chat (the code state, the files changed, the last test results); read a "
        "file only if the answer needs it. This turn is read-only: do not resume or change the task now.]")


# The facts of the chat's last coding run, for the answer (live 2026-11-07: "hai finito ?" after a run
# stopped at its step limit with 0 of 29 tests passing was answered "Codice scritto: ✅ Completo")
UNFINISHED = {"step_limit": "stopped at its step limit, NOT finished", "stuck": "stopped because it made no progress",
              "strategy_stop": "stopped after its strategy resets, NOT finished", "user_stop": "stopped by the user",
              "error": "ended with an error", "crash": "cut by a crash", "interrupted": "interrupted"}
FACTS_NOTE = ("[Facts of the last coding run in this chat (recorded by CarlEgid, not by you): {status}.\n{facts}\n"
              "Answer from these facts: say plainly what is done, what is verified and what is NOT done. Never call "
              "the work complete or working when it is not finished or its tests fail or did not run.]")


# A request to act after an unfinished run ("fai il punto e poi procedi per finire l'app", live 2026-11-17): the same
# facts, but the task goes on; "Answer from these facts" made qwen3.5:9b report and stop
GO_ON_NOTE = ("[Facts of the last coding run in this chat (recorded by CarlEgid, not by you): {status}.\n{facts}\n"
              "The person asks you to go on: start from these facts and carry the task on now with the tools (edit, "
              "run, test); a short status line first is fine, a plan or report alone is not. Never call the work "
              "complete or working when it is not finished or its tests fail or did not run.]")


# A request that asks to SEE what is left ("se non è pronta mostrami qui la todo list delle cose da fare", live
# 2026-11-21): GO_ON_NOTE's "a plan or report alone is not [fine]" sent qwen3.5:9b to write code instead of the list
SHOW_ASKED = re.compile(
    r"\b(?:mostra(?:mi|ci|re)?|fammi vedere|fai vedere|fammi|dimmi|elenca(?:mi)?|scrivimi|show(?: me)?|tell me|"
    r"list)\b.{0,80}?\b(?:todo|to-do|lista|elenco|cose (?:ancora )?da fare|cosa (?:manca|resta)|stato|"
    r"list|what(?:'s| is) (?:left|missing)|status)", re.IGNORECASE | re.DOTALL)
SHOW_NOTE = ("[Facts of the last coding run in this chat (recorded by CarlEgid, not by you): {status}.\n{facts}\n"
             "The person asks to SEE what is left: check these items against the code and the specification, keep "
             "the list current with update_todos, and write the list of what is NOT done in your answer, here in the "
             "chat. Do only the work the request itself asks for (e.g. launch the app only if it says so and the app "
             "is ready); when it is not ready, the list is the answer. Never call the work complete or working when "
             "it is not finished or its tests fail or did not run.]")


def asks_to_see(text: str) -> bool:
    """The request asks to be shown the list / state of what is left (SHOW_ASKED)."""
    return bool(SHOW_ASKED.search(text or ""))


def facts_note(services: Scheduling, conversation_id: str, act: bool = False, request: str = "") -> str:
    """The note with the last coding run's outcome and recorded facts ("" when there is none or it finished).
    act: the message asks to go on (GO_ON_NOTE), not a question about the work (FACTS_NOTE); a request that asks to
    see what is left gets SHOW_NOTE instead of GO_ON_NOTE."""
    store = getattr(services, "task_store", None)
    if store is None:
        return ""
    try:
        coding = [run for run in store.runs(conversation_id) if run.get("coding") and run.get("status") != "running"]
        if not coding:
            return ""
        run = coding[-1]
        state = store.state(run["id"])
        lines = list(state.get("closing_facts") or [])
        if not lines and state.get("files_changed"):
            lines.append("- Files changed: " + ", ".join(state["files_changed"][:25]))
        tests = ((state.get("verification") or {}).get("summary") or {})
        if not any("test" in line.lower() for line in lines) and tests.get("tests_status"):
            lines.append(f"- Tests: {tests['tests_status']}")
        open_items = _open_todos(conversation_id)
        if open_items:
            lines.append(open_items)
        status = UNFINISHED.get(str(run.get("status") or ""), "")
        if not status and not open_items and not any("FAILED" in line or "never run" in line for line in lines):
            return ""
        note = (SHOW_NOTE if asks_to_see(request) else GO_ON_NOTE) if act else FACTS_NOTE
        return note.format(status=status or "it ended", facts="\n".join(lines) or "- nothing recorded")
    except Exception:                                    # a help: the answer still comes
        return ""


MAX_OPEN_TODOS = 8


def _open_todos(conversation_id: str) -> str:
    """The todo items still open (the list of the task, restored after a restart): the work is NOT finished."""
    from engine.agents.review.todos import TODO_STORE
    items = TODO_STORE.unfinished(conversation_id)
    if not items:
        return ""
    shown = "; ".join(f"{item.id}: {item.text}" for item in items[:MAX_OPEN_TODOS])
    more = f"; ... {len(items) - MAX_OPEN_TODOS} more" if len(items) > MAX_OPEN_TODOS else ""
    return f"- Todo list: {len(items)} item(s) NOT done: {shown}{more}"


def is_work_question(text: str) -> bool:
    """True for a short question about the work already done (see the module docstring)."""
    clean = (text or "").strip().lower()
    if not clean or "\n" in clean or "```" in clean or len(clean.split()) > MAX_WORDS:
        return False
    if ACT.search(clean):
        return False
    from engine.agents.intent.change_request import asked_change
    if asked_change(text):                               # "Perché hai messo 0? Correggilo": a task
        return False
    return bool(ABOUT_WORK.search(clean)) and ("?" in clean or bool(QUESTION_VERB.match(clean)))


def enabled(settings) -> bool:
    return bool(getattr(getattr(settings, "agent", None), "work_question_first", False))
