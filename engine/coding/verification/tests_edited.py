"""
PC-8.7: the existing tests the agent edited in a turn, and why, shown with the delivery.

A changed test can be a correct update (the behaviour changed on purpose) or a way to go green; the test-integrity
guard (integrity_guard.py) catches the weakening, this notice tells every edit of a test that existed before the
turn, weakening or not, with the reason in the agent's own words:

  rows(session, texts, request)   [{"file", "tests": changed test names, "reason", "reason_source": answer | none,
                                  "requested": the request asked to change tests}] (new test files are not listed)
  reason_in(file, tests, texts)   the sentence of the agent's messages of the turn that names the file or one of its
                                  tests ("" when none: the delivery says no reason was given)
  question(rows)                  the one question for the agent when a reason is missing (asked once, at the end of
                                  the turn, only with agent.targeted_checks on: the notice alone only reports)

agent.tests_edited_notice (on): it only reads the turn's changes and messages.
"""

from __future__ import annotations

import re
from pathlib import Path, PurePosixPath
from typing import Any

from engine.core.service_views import ConversationStorage

MAX_FILES = 12
MAX_TESTS = 8
REASON_CHARS = 300
SENTENCE = re.compile(r"(?:[^.!?\n]|[.!?](?=\S))+[.!?]?")      # "tests/test_x.py" stays in its sentence
QUESTION = ("[Existing tests edited] You changed tests that existed before this turn: {files}. In your final answer, "
            "say in one sentence per file why each change was needed (the behaviour changed on purpose, the test was "
            "wrong...). Do not change them again only to answer this.")


def _names(framework: str, relative: str, original: str, current: str) -> list[str]:
    from engine.coding.verification.redgreen import changed_test_targets

    folder = PurePosixPath(relative).parent.as_posix()
    found = changed_test_targets(framework or ("pytest" if relative.endswith(".py") else "jest"), relative, original,
                                 current, "." if folder == "." else f"./{folder}") or []
    names = [item.replace("::", ".").split(".")[-1] if "::" in item or framework == "unittest" else item
             for item in found]
    return [name for name in names if name][:MAX_TESTS]


def reason_in(relative: str, tests: list[str], texts: list[str]) -> str:
    """The first sentence of the agent's texts that names the file (path, name or stem) or one of its tests."""
    name = PurePosixPath(relative).name
    stem = PurePosixPath(relative).stem
    needles = [relative, name, *(t for t in tests if len(t) > 4)] + ([stem] if len(stem) > 5 else [])
    for text in texts:
        for match in SENTENCE.finditer(text or ""):
            sentence = " ".join(match.group(0).split())
            if len(sentence) > 15 and any(needle in sentence for needle in needles):
                return sentence[:REASON_CHARS]
    return ""


def rows(session: Any, texts: list[str], request_text: str = "") -> list[dict]:
    """The edited pre-existing test files of the turn (module docstring); [] when there is none."""
    from engine.coding.verification.integrity_guard import asks_to_change_tests

    if session is None:
        return []
    changes = session.turn_changes()
    framework = getattr(getattr(session, "_framework", None), "name", "") or ""
    requested = asks_to_change_tests(request_text or "")
    found = []
    for relative, original in sorted(changes.tests.items()):
        if original is None:
            continue                                     # a new test file: not an edit of an existing test
        path = Path(session.root) / relative
        current = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
        tests = _names(framework, relative, original, current) if current else []
        reason = reason_in(relative, tests, texts)
        found.append({"file": relative, "tests": tests, "deleted": not path.is_file(), "reason": reason,
                      "reason_source": "answer" if reason else "none", "requested": requested})
    return found[:MAX_FILES]


def question(found: list[dict]) -> str:
    """The question for the agent when some edited test files have no reason ("" when all have one)."""
    missing = [row["file"] for row in found if not row["reason"] and not row["requested"]]
    return QUESTION.format(files=", ".join(missing)) if missing else ""


def turn_texts(context: Any, extra: str = "") -> list[str]:
    """The agent's messages of the current turn (after the last user message), the given text last."""
    texts: list[str] = []
    try:
        storage: ConversationStorage = context.services
        messages = storage.conversations.list_messages(context.conversation_id)
    except Exception:
        messages = []
    for message in reversed(messages or []):
        if message.get("role") == "user":
            break
        if message.get("role") == "assistant" and message.get("content"):
            texts.insert(0, str(message["content"]))
    return texts + ([extra] if extra else [])


def enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "agent", None), "tests_edited_notice", True))


__all__ = ["enabled", "question", "reason_in", "rows", "turn_texts"]
