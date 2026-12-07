"""
The steps of the fresh-installation phases (driver.py): what a new user does, through the engine's HTTP API, and
the checks of what lands on disk (the chats' database files, their schema version, the edited project).
"""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

from fresh_session import PASSWORD, conversation_of, errors_of, summary

CHAT_MODEL = "qwen3.5:4b"            # config/settings.yaml ollama.default_model
EMBEDDING_MODEL = "bge-m3"           # config/settings.yaml memory.embedding_model
USERNAME = "nuovo.utente"
DOCUMENT_FACT = "AZALEA-7"
RESUMED = "Resumed after the restart: plan.txt is in place."

_EDIT = {"edit_file": {"path": "calc.py", "old_text": "return a - b", "new_text": "return a + b"},
         "write_file": {"path": "calc.py", "content": "def add(a, b):\n    return a + b\n"}}
_TESTS = {"run_tests": {"target": "test_calc.py"}, "run_shell": {"command": "python -m pytest -q test_calc.py"}}
SCRIPTS = {
    "first": {
        "FRESH-CHAT": [{"text": "Hello! Nice to meet you."}],
        "FRESH-CODE": [{"tools": ["read_file"], "args": {"read_file": {"path": "calc.py"}}},
                       {"tools": ["edit_file", "write_file"], "args": _EDIT},
                       {"tools": ["run_tests", "run_shell"], "args": _TESTS},
                       {"text": "Fixed add(): the test passes."}],
        "FRESH-DOC": [{"tools": ["search_documents"], "args": {"search_documents": {"query": "garden pump seal"}}},
                      {"text": f"Your note says the pump needs a new seal every 18 months [1] ({DOCUMENT_FACT})."}],
        "FRESH-LATER": [{"text": "This chat comes after the backup."}],
    },
    "crash": {
        "FRESH-HANG": [{"tools": ["write_file"], "args": {"write_file": {"path": "plan.txt", "content": "step one\n"}}},
                       {"hang": True}],
    },
    "recover": {"FRESH-HANG": [{"text": RESUMED}] * 4},
}
SHARED_KEYS = ("chats", "backup")


def _share(report, **values) -> None:
    report.shared = {**getattr(report, "shared", {}), **values}


def _allow(browser):
    """Answers every permission dialog of the turn "allow once", as the user clicking it."""
    def on_event(event: dict) -> None:
        if event.get("type") == "permission_request":
            browser.ok(browser.post(f"/api/permissions/{event['request_id']}", {"decision": "allow_once"}),
                       f"allow {event.get('tool_name')}")
    return on_event


def _turn(browser, report, what: str, body: dict) -> tuple[str | None, list[dict]]:
    events = browser.chat(body, _allow(browser))
    report.check(not errors_of(events), f"{what}: the turn ended with an error", summary(events))
    report.check(events and events[-1].get("type") == "done", f"{what}: the turn did not end with done", summary(events))
    return conversation_of(events), events


def _tool_results(events: list[dict]) -> dict[str, dict]:
    return {event.get("name"): event for event in events if event.get("type") == "tool_result"}


# --------------------------------------------------------------------------- #
# Accounts and the Entity
# --------------------------------------------------------------------------- #

def _sign_up(browser, report) -> None:
    me = browser.ok(browser.get("/api/auth/me"), "me before signing up")
    report.check(me.get("user") is None, "a new installation already has a signed-in user", me)
    config = browser.ok(browser.get("/api/config"), "the interface's configuration")
    report.check((config.get("access") or {}).get("login_required"), "a new installation does not ask for an account",
                 config.get("access"))
    report.check(config.get("assistant_name") == "CarlEgid" and config.get("person") is None,
                 "a new installation does not speak as the Entity, CarlEgid, with no person",
                 {key: config.get(key) for key in ("assistant_name", "person")})
    signed = browser.ok(browser.post("/api/auth/register", {"username": USERNAME, "password": PASSWORD,
                                                            "display_name": "Nuovo Utente", "gender": "masculine"}),
                        "sign up")
    browser.token = signed["token"]
    report.check(signed["user"].get("role") == "admin", "the first account at this computer is not the owner",
                 signed["user"])


def _sign_in(browser, report) -> None:
    signed = browser.ok(browser.post("/api/auth/login", {"username": USERNAME, "password": PASSWORD}), "sign in")
    browser.token = signed["token"]



# --------------------------------------------------------------------------- #
# Turns
# --------------------------------------------------------------------------- #

def _coding_turn(browser, state, report) -> str | None:
    project = Path(state["project"])
    created = browser.ok(browser.post("/api/projects", {"name": "Progetto di prova", "code_folder": str(project)}),
                         "create the project")
    chat, events = _turn(browser, report, "coding turn", {
        "message": "FRESH-CODE add() in calc.py is wrong: fix it and run the tests", "project_id": created["id"],
        "interlocutor": "carlegid"})
    results = _tool_results(events)
    report.check("return a + b" in (project / "calc.py").read_text(encoding="utf-8"),
                 "the coding turn did not edit calc.py", summary(events))
    tests = results.get("run_tests") or results.get("run_shell")
    report.check(tests is not None and tests.get("ok") and "1 passed" in str(tests.get("output")),
                 "the coding turn's test run did not pass", tests or summary(events))
    return chat


def _document_turn(browser, state, report) -> str | None:
    source = browser.ok(browser.post("/api/knowledge/sources", {"path": state["documents"]}), "add a documents folder")
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        listed = browser.ok(browser.get("/api/knowledge/sources"), "documents folders")
        found = next((item for item in listed if item.get("id") == source.get("id")), {})
        if int(found.get("file_count") or found.get("files") or 0) >= 1 and found.get("status") not in ("indexing",):
            break
        time.sleep(0.3)
    report.notes.append(f"documents source: {found}")
    chat, events = _turn(browser, report, "document turn",
                         {"message": "FRESH-DOC what does my note say about the garden pump?"})
    search = _tool_results(events).get("search_documents")
    report.check(search is not None and DOCUMENT_FACT in str(search.get("output")),
                 "the document search did not find the indexed note", search or summary(events))
    return chat


# --------------------------------------------------------------------------- #
# Where the chats are, and their schema
# --------------------------------------------------------------------------- #

def chat_files(data_dir: Path) -> dict[str, dict]:
    """Every SQLite file under the data folder with a conversations table: its ids and user_version (read-only)."""
    found = {}
    for path in sorted(data_dir.rglob("*.sqlite3")):
        if "backups" in path.relative_to(data_dir).parts:
            continue
        uri = f"file:{path.as_posix()}?mode=ro"
        try:
            connection = sqlite3.connect(uri, uri=True)
            try:
                version = connection.execute("PRAGMA user_version").fetchone()[0]
                tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                ids = [row[0] for row in connection.execute("SELECT id FROM conversations")] \
                    if "conversations" in tables else []
            finally:
                connection.close()
        except sqlite3.Error as exc:
            found[str(path.relative_to(data_dir))] = {"error": str(exc)}
            continue
        found[str(path.relative_to(data_dir))] = {"version": version, "conversations": ids,
                                                  "tables": len(tables)}
    return found


def _storage(state, report, chats: dict) -> None:
    from engine.storage.main_migrations import MAIN_STEPS
    from engine.core.settings import get_settings

    data_dir = get_settings().paths.data_dir
    from engine.core import accounts_folder

    cards = sorted(str(path.relative_to(data_dir)) for name in (accounts_folder.NAME, accounts_folder.LEGACY_NAME)
                   for path in (data_dir / name).rglob("person.json"))
    report.check(not cards, "a new installation made a person's card (storage.legacy_persons is off)", cards)
    files = chat_files(data_dir)
    report.notes.append(f"chat files: { {name: {k: v for k, v in info.items() if k != 'conversations'} for name, info in files.items()} }")
    where = {chat: [name for name, info in files.items() if chat in info.get("conversations", [])]
             for chat in chats.values() if chat}
    report.notes.append(f"chats stored in: {where}")
    for name, info in files.items():
        report.check("error" not in info, f"{name} cannot be read", info.get("error"))
        # the framework's file; with chat spaces every space's file too (without, the attached file has no version)
        if name == "chat_history.sqlite3" or (state["chat_spaces"] and info.get("conversations") is not None
                                              and "conversations" in name):
            report.check(info.get("version") == len(MAIN_STEPS),
                         f"{name} is at schema step {info.get('version')}, not the latest {len(MAIN_STEPS)}")
    for label, chat in chats.items():
        report.check(len(where.get(chat, [])) == 1, f"the {label} chat is not in exactly one database file",
                     where.get(chat))
    if not state["chat_spaces"]:
        return
    system = [name for name in where.get(chats.get("coding"), []) if "CARLEGID_SYSTEM" in name]
    report.check(system, "chat spaces on: the coding chat with CarlEgid is not in data/CARLEGID_SYSTEM",
                 where.get(chats.get("coding")))


# --------------------------------------------------------------------------- #
# Phases
# --------------------------------------------------------------------------- #

def phase_first(browser, state, report) -> None:
    report.step("health", lambda: browser.ok(browser.get("/api/health"), "health"))
    report.step("sign up", lambda: _sign_up(browser, report))
    state.update(getattr(report, "shared", {}))
    chats = {}
    chats["plain"] = report.step("plain chat", lambda: _turn(
        browser, report, "plain chat", {"message": "FRESH-CHAT hello, I just installed you"})[0])
    chats["coding"] = report.step("coding turn", lambda: _coding_turn(browser, state, report))
    chats["document"] = report.step("document turn", lambda: _document_turn(browser, state, report))
    report.step("storage", lambda: _storage(state, report, chats))
    backup = report.step("backup", lambda: browser.ok(browser.post("/api/backups"), "create a backup"))
    later = report.step("later chat", lambda: _turn(browser, report, "later chat",
                                                    {"message": "FRESH-LATER one more"})[0])
    _share(report, chats={**chats, "later": later}, backup=(backup or {}).get("name"))


def phase_crash(browser, state, report) -> None:
    report.step("sign in", lambda: _sign_in(browser, report))
    browser.chat({"message": "FRESH-HANG write plan.txt, then keep working"}, _allow(browser))
    report.failures.append("the hanging turn ended: the process was not killed")


def _resume(browser, state, report) -> None:
    interrupted = browser.ok(browser.get("/api/chat-interrupted"), "interrupted chats")["conversations"]
    report.check(len(interrupted) == 1, "the cut turn is not listed as interrupted after the restart", interrupted)
    if not interrupted:
        return
    chat = interrupted[0]["conversation_id"]
    _, events = _turn(browser, report, "resumed turn", {"conversation_id": chat, "message": "", "resume": True})
    detail = browser.ok(browser.get(f"/api/conversations/{chat}"), "the resumed chat")
    messages = detail.get("messages") or []
    report.check(messages and messages[-1].get("content") == RESUMED, "the resumed turn's answer is not the last message",
                 [m.get("content") for m in messages][-4:])
    calls = [call.get("id") for m in messages if m.get("role") == "assistant" for call in (m.get("tool_calls") or [])]
    results = [m.get("tool_call_id") for m in messages if m.get("role") == "tool"]
    report.check(sorted(calls) == sorted(results), "a tool call of the cut turn has no result", (calls, results))
    left = browser.ok(browser.get("/api/chat-interrupted"), "interrupted chats")["conversations"]
    report.check(left == [], "the resumed chat is still listed as interrupted", left)
    _share(report, chats={**state.get("chats", {}), "resumed": chat})


def _restore(browser, state, report) -> None:
    name = state.get("backup")
    if not report.check(name, "no backup was made in the first phase"):
        return
    restored = browser.ok(browser.post(f"/api/backups/{name}/restore"), "restore the backup")
    report.notes.append(f"restore: { {k: v for k, v in restored.items() if k != 'stores'} }")
    _sign_in(browser, report)                         # the restored sessions are the backup's: sign in again
    chats = state.get("chats") or {}
    for label in ("plain", "coding", "document"):
        if chats.get(label):
            found = browser.get(f"/api/conversations/{chats[label]}")
            report.check(found.status_code == 200, f"the {label} chat is missing after the restore", found.status_code)
    for label in ("later", "resumed"):
        if chats.get(label):
            found = browser.get(f"/api/conversations/{chats[label]}")
            report.check(found.status_code == 404, f"the {label} chat (after the backup) survived the restore",
                         found.status_code)


def phase_recover(browser, state, report) -> None:
    report.step("sign in", lambda: _sign_in(browser, report))
    report.step("first chats kept", lambda: [
        report.check(browser.get(f"/api/conversations/{chat}").status_code == 200, f"the {label} chat is gone")
        for label, chat in (state.get("chats") or {}).items() if chat])
    report.step("resume", lambda: _resume(browser, state, report))
    report.step("restore", lambda: _restore(browser, state, report))
