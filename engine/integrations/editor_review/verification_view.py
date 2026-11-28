"""The latest verification of a chat as editor diagnostics and test evidence."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any


from engine.integrations.editor_review.common import (
    CARD_KINDS,
    ERROR_LEVELS,
    HINT_LEVELS,
    INTERJECTION_PREFIX,
    WARNING_LEVELS,
)
from engine.integrations.editor_review.review_changes import _code_root, _relative
from engine.core.service_views import ChatAgenda, ConversationStorage


def severity_of(value: Any, blocking: bool = False) -> str:
    if blocking:
        return "error"
    text = str(value or "").strip().lower()
    if text in ERROR_LEVELS:
        return "error"
    if text in WARNING_LEVELS:
        return "warning"
    if text in HINT_LEVELS:
        return "hint"
    return "information"


def _line(value: Any) -> int:
    try:
        return max(1, int(value))
    except (TypeError, ValueError):
        return 1


def _turns(messages: list[dict]) -> list[list[dict]]:
    """Messages grouped by turn (a turn starts with a user message that is not an interjection)."""
    turns: list[list[dict]] = []
    for message in messages:
        starts = message["role"] == "user" and not str(message.get("content") or "").startswith(INTERJECTION_PREFIX)
        if starts or not turns:
            turns.append([])
        turns[-1].append(message)
    return turns


def _cards(turn: list[dict], kind: str) -> list[dict]:
    return [a for m in turn if m["role"] == "assistant" for a in (m.get("attachments") or [])
            if isinstance(a, dict) and a.get("kind") == kind]


def latest_verification(services: ConversationStorage, conversation_id: str) -> tuple[dict | None, str | None]:
    """
    Verification card of the latest coding turn (with its message id). A later coding turn without a card (e.g.
    verification off) clears it; turns that are not about code (no card at all) are skipped.
    """
    messages = services.conversations.list_messages(conversation_id)
    for turn in reversed(_turns(messages)):
        cards = [a for m in turn if m["role"] == "assistant" for a in (m.get("attachments") or [])
                 if isinstance(a, dict) and a.get("kind") in CARD_KINDS]
        if not cards:
            continue
        verification = [c for c in cards if c.get("kind") == "verification"]
        if not verification:
            return None, None
        holder = next(m for m in turn if m["role"] == "assistant" and verification[-1] in (m.get("attachments") or []))
        return verification[-1], holder["id"]
    return None, None


def diagnostics_from_card(card: dict | None, root: Path | None) -> list[dict]:
    """Problems with a file (and a line) found by the verification: static checks, security gate, findings..."""
    if not card:
        return []
    rows: list[dict] = []

    def add(file: Any, line: Any, severity: str, message: str, source: str, code: Any = "") -> None:
        if not file or not str(message).strip():
            return
        path = Path(str(file))
        if not path.is_absolute() and root is not None:
            path = root / path
        rows.append({"file": str(path), "relative": _relative(path, root), "line": _line(line), "severity": severity,
                     "message": str(message).strip()[:1000], "source": source, "code": str(code or "")})

    for problem in (card.get("static") or {}).get("problems") or []:
        add(problem.get("file"), problem.get("line"), severity_of(problem.get("severity") or "warning"),
            problem.get("message"), f"CarlEgid {problem.get('tool') or 'static'}".strip(), problem.get("code"))
    security = card.get("security") or {}
    for item in security.get("sast") or []:
        message = str(item.get("message") or "") + (f" ({item['advice']})" if item.get("advice") else "")
        add(item.get("file"), item.get("line"), severity_of(item.get("severity"), bool(item.get("blocking"))), message,
            f"CarlEgid security {item.get('tool') or ''}".strip(), item.get("rule"))
    for item in security.get("secrets") or []:
        if item.get("allowed"):
            continue
        add(item.get("file"), item.get("line"), "error",
            f"Possible secret: {item.get('description') or item.get('rule') or ''} {item.get('masked') or ''}".strip(),
            "CarlEgid security", item.get("rule"))
    for finding in card.get("findings") or []:
        message = str(finding.get("message") or "")
        if finding.get("evidence"):
            message += f" — {finding['evidence']}"
        if finding.get("sent_to_fix"):
            message += " [sent to the agent to fix]"
        source = "CarlEgid review" if finding.get("source") == "reviewer" else "CarlEgid verification"
        add(finding.get("file"), finding.get("line"), severity_of(finding.get("severity")), message, source,
            finding.get("category"))
    for mutant in (card.get("mutation") or {}).get("surviving") or []:
        add(mutant.get("file"), mutant.get("line"), "information",
            f"Surviving mutant ({mutant.get('operator') or ''}): {mutant.get('mutation') or ''} — no test noticed "
            f"this change", "CarlEgid mutation")
    for item in card.get("uncovered") or []:
        match = re.match(r"^(.*?):(\d+)(?:-(\d+))?$", str(item))
        if match:
            add(match.group(1), match.group(2), "hint", "Changed lines not executed by any test", "CarlEgid coverage")
    unique, seen = [], set()
    for row in rows:
        key = (row["file"], row["line"], row["message"])
        if key not in seen:
            seen.add(key)
            unique.append(row)
    return unique


def diagnostics(services: ConversationStorage, conversation_id: str) -> dict:
    card, message_id = latest_verification(services, conversation_id)
    root = _code_root(services, conversation_id)
    return {"message_id": message_id, "card_id": (card or {}).get("id"), "status": (card or {}).get("status"),
            "root": str(root) if root else None, "diagnostics": diagnostics_from_card(card, root)}


def split_test_id(test_id: str) -> tuple[str | None, list[str]]:
    """"tests/test_a.py::TestX::test_y[1]" -> ("tests/test_a.py", ["TestX", "test_y[1]"]); no file part -> None."""
    text = str(test_id).strip()
    if "::" in text:
        file, *names = text.split("::")
        return file or None, [n for n in names if n] or [text]
    match = re.match(r"^(\S+\.[A-Za-z]\w*)\s+>\s+(.+)$", text)       # "src/a.test.js > suite > test" (vitest/jest)
    if match:
        return match.group(1), [part.strip() for part in match.group(2).split(" > ") if part.strip()]
    return None, [text]


def evidence(services: ChatAgenda, conversation_id: str, run_id: str | None = None) -> dict:
    """
    Test runs recorded in a turn (latest turn with test runs by default) with the per-test results, merged into one
    status per test (later runs win), plus the flags of the verification card (regression, pre-existing, red/green
    proof, flaky).
    """
    store = getattr(services, "task_store", None)
    root = _code_root(services, conversation_id)
    runs_list = store.runs(conversation_id) if store is not None else []
    chosen, events = None, []
    candidates = [r for r in runs_list if r["id"] == run_id] if run_id else list(reversed(runs_list))
    for run in candidates:
        events = [e for e in store.events(run["id"]) if e.get("kind") == "test"]
        if events or run_id:
            chosen = run
            break
    card, message_id = latest_verification(services, conversation_id)
    tests: dict[str, dict] = {}

    def record_status(test: str, status: str, message: str = "") -> None:
        entry = tests.setdefault(test, {"id": test, "status": status, "flags": [], "message": ""})
        entry["status"] = status
        if message:
            entry["message"] = message

    runs_out = []
    for event in events:
        results = event.get("results") or {}
        if any(results.get(key) for key in ("passed", "failed", "errored", "skipped")):
            for key, status in (("passed", "passed"), ("failed", "failed"), ("errored", "errored"),
                                ("skipped", "skipped")):
                for test in results.get(key) or []:
                    record_status(test, status)
        else:
            for test in event.get("failing") or []:
                record_status(str(test), "failed")
        runs_out.append({"source": event.get("source"), "command": event.get("command"), "ok": event.get("ok"),
                         "passed": event.get("passed"), "failed": event.get("failed"), "at": event.get("at"),
                         "framework": event.get("framework") or "", "full_suite": event.get("full_suite"),
                         "in_copy": event.get("in_copy"), "has_results": bool(results)})
    card_tests = (card or {}).get("tests") or {}
    for test in card_tests.get("failing") or []:
        if test not in tests:
            record_status(str(test), "failed")
    flags = (("regressions", "regression"), ("pre_existing", "pre_existing"))
    for key, flag in flags:
        for test in card_tests.get(key) or []:
            tests.setdefault(str(test), {"id": str(test), "status": "failed", "flags": [], "message": ""})["flags"].append(flag)
    for item in (card or {}).get("red_green") or []:
        test = str(item.get("test") or "")
        if test:
            tests.setdefault(test, {"id": test, "status": "passed", "flags": [], "message": ""})["flags"].append(
                "proven" if item.get("status") == "proven" else "ineffective")
    for test in (card or {}).get("flaky") or []:
        tests.setdefault(str(test), {"id": str(test), "status": "passed", "flags": [], "message": ""})["flags"].append("flaky")
    rows = []
    for entry in tests.values():
        file, names = split_test_id(entry["id"])
        path = None
        if file:
            candidate = Path(file)
            path = str(candidate if candidate.is_absolute() or root is None else root / candidate)
        rows.append({**entry, "file": file, "path": path, "names": names})
    return {"run_id": chosen["id"] if chosen else None, "message_id": message_id,
            "root": str(root) if root else None, "runs": runs_out, "tests": rows,
            "summary": {key: card_tests.get(key) for key in ("ran", "ok", "passed", "failed", "after_last_change",
                                                              "impact", "full_suite")} if card_tests else None}
