"""
One compact example of a successful workflow for SMALL models (TODO P21; experimental, off by default).

When a coding turn finishes with its verification passed, the steps that worked are summarised deterministically from
the run's tool events (engine/agents/runs/task_store/), e.g.

    1. localize: search_code 'parse_date' -> parsing.py:12  2. read parsing.py
    3. reproduce: run_tests tests/test_parsing.py (1 failing)  4. edit parsing.py (replace_symbol parse_date)
    5. verify: run_tests -> all passed (14)

and stored with the embedding of the request (table workflow_examples, at most MAX_PER_USER per user, newest first).
In a later coding turn of a small model, the ONE stored workflow most similar to the request (cosine of the request
embedding the turn already computed, at least MIN_SIMILARITY) goes into the turn note as a low-priority candidate of
the context budget (engine/agents/loop/context_budget.py WORKFLOW), capped at MAX_NOTE_TOKENS. Never the whole trajectory.

Switch: agent.workflow_examples (default false) + model_profile POLICY "workflow_example" (small models only, also
agent.assist_off). Off = nothing is read, written or added: the prompt is byte-identical to before.

What is stored (precision first: a wrong example is worse than none):
  - only coding turns that ended "finished" with at least one edit and verification passed (the verification summary
    says tests passed, else the last test run came after the last edit and passed), no blocking verification finding,
    no contradicted claim, no denied permission;
  - never from temporary chats, frozen-memory turns (evaluations and benchmarks always freeze the memory),
    autonomous turns (automations, benchmarks: nobody watched the outcome, and storing a benchmark's solution would
    contaminate the very benchmark that must measure this feature) or network (restricted) users;
  - the request and the steps go through the secret scanner (mask_secrets) and the home folder becomes "~".
Reading: frozen-memory turns DO read the store when the setting is on (read-only; they never write): the setting is
the A/B switch the comprehension eval and the coding bench need to measure it. Deleting a chat deletes its examples.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
from collections import OrderedDict
from typing import Any

import numpy as np

from engine.core.ids import new_id, utc_now_iso
from engine.llm.context.context_builder import clip_to_tokens, estimate_text_tokens
from engine.core.service_views import ChatContext, ChatModels, ModelAccess

logger = logging.getLogger(__name__)

SETTING = "workflow_examples"
POLICY_NAME = "workflow_example"         # engine/coding/assist/model_profile.py POLICY (small models only)
MIN_SIMILARITY = 0.86                    # cosine request vs stored request: only a clearly similar task
DUPLICATE_SIMILARITY = 0.98              # the same request again: the newer workflow replaces the older one
MAX_PER_USER = 200
MAX_CACHED_VECTORS = 4 * MAX_PER_USER    # parsed embeddings kept in memory (stored_vector)
_VECTORS: OrderedDict[tuple[str, int], np.ndarray] = OrderedDict()
MAX_STEPS = 8
MAX_NOTE_TOKENS = 220
MAX_REQUEST_CHARS = 200
NOTE_TITLE = "## A similar task that worked before (example of the steps; adapt them, do not copy blindly)"

LOCALIZE_TOOLS = {"search_code", "find_files", "list_directory", "code_navigation", "localize", "find_related",
                  "file_outline", "explore", "usage_examples", "lookup_api"}
READ_TOOLS = {"read_file", "inspect_file"}
RUN_TOOLS = {"run_python", "run_shell", "python_session", "shell_session", "trace_execution", "probe_function"}
EDIT_TOOLS = {"edit_file", "multi_edit", "write_file", "replace_symbol", "apply_patch", "refactor"}
SKIPPED_TOOLS = {"update_todos", "update_working_memory", "find_tools", "load_instructions", "remember", "ask_user",
                 "start_debugging", "editor_context"}

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS workflow_examples (
        id               TEXT PRIMARY KEY,
        user_id          TEXT,
        conversation_id  TEXT REFERENCES conversations(id) ON DELETE CASCADE,
        run_id           TEXT,
        request          TEXT NOT NULL,
        steps            TEXT NOT NULL,          -- JSON list of step lines
        model            TEXT,                   -- model that did the work
        embedding_model  TEXT NOT NULL,
        embedding        TEXT NOT NULL,          -- JSON vector of the request
        created_at       TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_workflow_examples_user ON workflow_examples(user_id, created_at)",
)


# --------------------------------------------------------------------------- #
# Switch
# --------------------------------------------------------------------------- #

def enabled(settings: Any) -> bool:
    return bool(getattr(getattr(settings, "agent", None), SETTING, False))


def wants_example(model: Any, settings: Any, coding: bool, measured_weak: bool = False) -> bool:
    """
    On for this turn: setting on, coding turn, a model with tools in the "small" class (model_profile POLICY), or a
    model whose tool calls were MEASURED weak on this machine (engine/llm/catalogue/model_card.py).
    """
    if not coding or not enabled(settings) or not getattr(model, "has_tools", False):
        return False
    if measured_weak:
        return True
    from engine.coding.assist.model_profile import profile_of, wants
    agent = getattr(settings, "agent", None)
    return wants(POLICY_NAME, profile_of(model, agent), agent)


# --------------------------------------------------------------------------- #
# Success filter and step summary (deterministic, from the run's events)
# --------------------------------------------------------------------------- #

def verified(state: dict, events: list[dict]) -> bool:
    """Tests passed after the last edit (same rule as scripts/training/export_trajectories.py)."""
    summary = ((state.get("verification") or {}).get("summary") or {})
    if summary.get("tests_status"):
        return summary["tests_status"] == "passed"
    last_patch = max((i for i, e in enumerate(events) if e.get("kind") == "patch"), default=-1)
    tests = [(i, e) for i, e in enumerate(events) if e.get("kind") == "test"]
    if not tests:
        return False
    index, last = tests[-1]
    return index > last_patch and bool(last.get("ok"))


def rejection(run: dict | None, state: dict, events: list[dict]) -> str | None:
    """Why the run is not a verified successful coding workflow (None = store it)."""
    if not run or run.get("status") != "finished":
        return "not_finished"
    if not any(e.get("kind") == "patch" for e in events):
        return "no_edit"
    if not verified(state, events):
        return "not_verified"
    findings = (state.get("verification") or {}).get("findings") or []
    if any(f.get("blocking") for f in findings if isinstance(f, dict)):
        return "blocking_findings"
    if (state.get("claims") or {}).get("contradicted"):
        return "contradicted_claims"
    if any(e.get("kind") == "tool" and e.get("denied") for e in events):
        return "permission_denied"
    return None


def _arguments(raw: Any) -> dict:
    if isinstance(raw, dict):
        return raw
    text = str(raw or "")
    try:
        value = json.loads(text)
        return value if isinstance(value, dict) else {}
    except ValueError:                                  # cut by short_json: the simple string fields still parse
        return {key: value for key, value in re.findall(r'"(\w+)":\s*"((?:[^"\\]|\\.)*)"', text)}


def _short(value: Any, limit: int = 40) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _location(output: str) -> str:
    """First "file:line" of a search output ("parsing.py:12: def parse_date" -> "parsing.py:12")."""
    match = re.search(r"([\w./\\-]+\.\w+):(\d+)", output or "")
    return f"{match.group(1)}:{match.group(2)}" if match else ""


def _test_outcome(event: dict) -> str:
    passed, failed = event.get("passed"), event.get("failed")
    if event.get("ok"):
        return f"all passed ({passed})" if passed else "all passed"
    return f"{failed} failing" if failed else "failing"


def _target(arguments: dict) -> str:
    for key in ("path", "target", "test", "tests", "file", "command", "pattern"):
        if arguments.get(key):
            return _short(arguments[key], 50)
    return ""


def compact_steps(events: list[dict]) -> list[str]:
    """
    The steps of the run as short lines ("localize: search_code 'x' -> a.py:3", "edit a.py (replace_symbol f)",
    "verify: run_tests -> all passed (14)"). Consecutive reads are merged; failed calls are left out (they are not
    the workflow that worked); at most MAX_STEPS lines (the beginning and the end are kept).
    """
    steps: list[str] = []
    edited = False
    tests = [e for e in events if e.get("kind") == "test" and e.get("source") == "run_tests"]
    test_index = 0
    for event in events:
        if event.get("kind") != "tool":
            continue
        name = str(event.get("name") or "")
        arguments = _arguments(event.get("arguments"))
        if name == "run_tests":
            test = tests[test_index] if test_index < len(tests) else {"ok": event.get("ok")}
            test_index += 1
            if not test.get("ok") and test.get("passed") is None and not test.get("failed"):
                continue                                   # the call itself failed (bad path...): not a test result
            target = _target(arguments)
            phase = "verify" if edited else "reproduce"
            steps.append(f"{phase}: run_tests{' ' + target if target else ''} -> {_test_outcome(test)}")
            continue
        if not event.get("ok") or name in SKIPPED_TOOLS:
            continue
        if name in LOCALIZE_TOOLS:
            query = arguments.get("pattern") or arguments.get("query") or arguments.get("symbol") \
                or arguments.get("name") or arguments.get("path") or ""
            where = _location(str(event.get("output_head") or ""))
            steps.append(f"localize: {name}{' ' + repr(_short(query)) if query else ''}{' -> ' + where if where else ''}")
        elif name in READ_TOOLS:
            path = _short(arguments.get("path"), 50)
            if steps and steps[-1].startswith("read ") and path and path not in steps[-1]:
                steps[-1] = f"{steps[-1]}, {path}"
            elif not (steps and steps[-1] == f"read {path}"):
                steps.append(f"read {path}" if path else "read the code")
        elif name in EDIT_TOOLS:
            edited = True
            path = _short(arguments.get("path"), 50)
            symbol = arguments.get("symbol") or arguments.get("name") or ""
            detail = f"{name} {_short(symbol)}" if symbol else name
            line = f"edit {path} ({detail})" if path else f"edit ({detail})"
            if not (steps and steps[-1] == line):
                steps.append(line)
        elif name in RUN_TOOLS:
            phase = "check" if edited else "reproduce"
            steps.append(f"{phase}: {name}" + (f" {_short(arguments.get('command'), 50)}" if arguments.get("command") else ""))
    last_patch = max((i for i, e in enumerate(events) if e.get("kind") == "patch"), default=-1)
    final = [e for e in events[last_patch + 1:] if e.get("kind") == "test"]
    if edited and final and final[-1].get("ok") and not (steps and steps[-1].startswith("verify:")
                                                         and "passed" in steps[-1]):
        steps.append(f"verify (automatic check): tests -> {_test_outcome(final[-1])}")
    if len(steps) > MAX_STEPS:                             # keep how it started and how it ended
        head = MAX_STEPS // 2
        steps = steps[:head] + ["..."] + steps[-(MAX_STEPS - head - 1):]
    return steps


# --------------------------------------------------------------------------- #
# Privacy
# --------------------------------------------------------------------------- #

def scrub(text: str) -> str:
    """Secrets masked (secret scanner) and the home folder replaced by "~"."""
    from engine.coding.verification.security_gate import mask_secrets
    masked, _ = mask_secrets(str(text or ""))
    home = os.path.expanduser("~")
    return masked.replace(home, "~") if home and home != "~" else masked


# --------------------------------------------------------------------------- #
# Note
# --------------------------------------------------------------------------- #

def example_note(request: str, steps: list[str], max_tokens: int = MAX_NOTE_TOKENS) -> str:
    """The turn-note section: the earlier request and its numbered steps, within max_tokens."""
    if not steps:
        return ""
    head = f'{NOTE_TITLE}\nEarlier request: "{_short(request, MAX_REQUEST_CHARS)}"\nSteps that worked:'
    lines = [f"{i}. {step}" for i, step in enumerate(steps, 1)]
    text = head + "\n" + "\n".join(lines)
    while estimate_text_tokens(text) > max_tokens and len(lines) > 2:
        lines.pop(len(lines) // 2)                           # drop from the middle: start and end matter most
        text = head + "\n" + "\n".join(lines)
    return text if estimate_text_tokens(text) <= max_tokens else clip_to_tokens(text, max_tokens)


# --------------------------------------------------------------------------- #
# Store
# --------------------------------------------------------------------------- #

def cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


def cosines(query, vectors: list) -> np.ndarray:
    """cosine(query, v) for every stored vector at once (numpy; 0 for a vector of another length or a zero norm)."""
    if query is None or not len(query) or not len(vectors):
        return np.zeros(len(vectors))
    target = np.asarray(query, dtype=np.float64)
    scores = np.zeros(len(vectors))
    same = [i for i, vector in enumerate(vectors) if vector is not None and len(vector) == len(target)]
    if not same:
        return scores
    matrix = np.vstack([np.asarray(vectors[i], dtype=np.float64) for i in same])
    norms = np.linalg.norm(matrix, axis=1) * np.linalg.norm(target)
    with np.errstate(divide="ignore", invalid="ignore"):
        values = np.where(norms > 0, matrix @ target / np.where(norms > 0, norms, 1.0), 0.0)
    scores[same] = values
    return scores


def stored_vector(row) -> np.ndarray:
    """
    The embedding of a stored row, parsed once: a row's embedding never changes after its INSERT, and parsing ~200
    JSON vectors at every coding turn was most of the lookup's time. Cached by row id (bounded, least recent out).
    """
    key = (row["id"], len(row["embedding"] or ""))
    vector = _VECTORS.get(key)
    if vector is None:
        vector = _VECTORS[key] = np.asarray(json.loads(row["embedding"] or "[]"), dtype=np.float64)
        while len(_VECTORS) > MAX_CACHED_VECTORS:
            _VECTORS.popitem(last=False)
    else:
        _VECTORS.move_to_end(key)
    return vector


class WorkflowExampleStore:
    """Table workflow_examples (created here, additive: CREATE IF NOT EXISTS)."""

    def __init__(self, database):
        self._db = database
        with self._db.transaction() as conn:
            for statement in SCHEMA:
                conn.execute(statement)

    def add(self, user_id: str | None, conversation_id: str | None, run_id: str | None, request: str,
            steps: list[str], model: str, embedding_model: str, embedding: list[float],
            max_per_user: int = MAX_PER_USER) -> str:
        example_id = new_id()
        rows = self._db.query("SELECT id, embedding FROM workflow_examples WHERE user_id IS ? AND embedding_model = ?",
                              (user_id, embedding_model))
        scores = cosines(embedding, [stored_vector(row) for row in rows])
        same = [row["id"] for row, score in zip(rows, scores) if score >= DUPLICATE_SIMILARITY]
        with self._db.transaction() as conn:
            for old in same:                                 # the same request again: the newer workflow wins
                conn.execute("DELETE FROM workflow_examples WHERE id = ?", (old,))
            conn.execute(
                """INSERT INTO workflow_examples (id, user_id, conversation_id, run_id, request, steps, model,
                                                  embedding_model, embedding, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (example_id, user_id, conversation_id, run_id, request, json.dumps(steps, ensure_ascii=False), model,
                 embedding_model, json.dumps(embedding), utc_now_iso()))
            conn.execute("DELETE FROM workflow_examples WHERE id IN (SELECT id FROM workflow_examples WHERE user_id IS ? "
                         "ORDER BY created_at DESC, rowid DESC LIMIT -1 OFFSET ?)", (user_id, max(1, max_per_user)))
        return example_id

    def count(self, user_id: str | None) -> int:
        return int(self._db.query("SELECT COUNT(*) AS n FROM workflow_examples WHERE user_id IS ?", (user_id,))[0]["n"])

    def best(self, user_id: str | None, embedding_model: str, embedding: list[float],
             min_similarity: float = MIN_SIMILARITY) -> tuple[float, dict] | None:
        """The most similar stored workflow of the user at least min_similarity similar (newest wins a tie)."""
        if not embedding:
            return None
        rows = self._db.query("SELECT * FROM workflow_examples WHERE user_id IS ? AND embedding_model = ? "
                              "ORDER BY created_at DESC, rowid DESC LIMIT ?", (user_id, embedding_model, MAX_PER_USER))
        scores = cosines(embedding, [stored_vector(row) for row in rows])
        if not scores.size:
            return None
        index = int(np.argmax(scores))                   # the first maximum: the newest row wins a tie
        score = float(scores[index])
        if score < min_similarity:
            return None
        row = rows[index]
        return score, {**dict(row), "steps": json.loads(row["steps"] or "[]")}


# --------------------------------------------------------------------------- #
# Turn hooks (ChatRunner)
# --------------------------------------------------------------------------- #

async def _request_vector(services: ModelAccess, text: str) -> tuple[str, list[float]]:
    """The request's embedding: the turn already computed it (_embed_turn_text), so this is a cache hit."""
    model = services.settings.memory.embedding_model
    vectors = await services.ollama.embed(model, [text])
    return model, list(vectors[0]) if vectors else []


async def lookup(services: ChatModels, model, request, user_text: str, coding: bool,
                 measured_weak: bool = False) -> tuple[str, float] | None:
    """(note, similarity) of the one stored workflow similar enough to this request, or None. Never raises."""
    try:
        if request.restricted or not user_text.strip() or not wants_example(model, services.settings, coding, measured_weak):
            return None
        embedding_model, vector = await _request_vector(services, user_text)
        found = WorkflowExampleStore(services.database).best(request.user_id, embedding_model, vector)
        if found is None:
            return None
        score, row = found
        note = example_note(row["request"], row["steps"])
        return (note, score) if note else None
    except Exception as exc:                            # a help: never breaks the turn
        logger.info("Workflow example not looked up: %s", exc)
        return None


async def record_turn(services: ChatContext, task_store, recorder, request, conversation: dict | None, coding: bool,
                      model_name: str = "", request_text: str = "", emit=None) -> str | None:
    """
    End of a turn: the run's workflow PROPOSED on a card when the turn qualifies (module docstring) and the chat can
    show it (emit); stored directly otherwise. Returns the reason it was not stored ("" when stored or proposed;
    None when the feature is off). request_text: the text the turn embedded (a cache hit); default the run's
    request. Never raises.
    """
    if not enabled(services.settings) or recorder is None or not coding:
        return None
    try:
        if request.temporary or (conversation or {}).get("temporary"):
            return "temporary_chat"
        if request.freeze_memory:
            return "frozen_memory"
        if getattr(request, "autonomous", False):
            return "autonomous"
        if request.restricted:
            return "restricted_user"
        run = task_store.run(recorder.run_id)
        state, events = task_store.state(recorder.run_id), task_store.events(recorder.run_id)
        reason = rejection(run, state, events)
        if reason:
            return reason
        steps = [scrub(step) for step in compact_steps(events)]
        text = str(request_text or (run or {}).get("request_text") or "")
        if not steps or not text.strip():
            return "no_steps"
        embedding_model, vector = await _request_vector(services, text)
        if not vector:
            return "no_embedding"
        if emit is not None and (conversation or {}).get("id"):
            from engine.memory.learning_proposals import propose_workflow

            proposed = await propose_workflow(services, conversation["id"], request.user_id, recorder.run_id,
                                              scrub(text)[:2000], steps, model_name, embedding_model, vector, emit)
            return "" if proposed else "already_proposed"
        WorkflowExampleStore(services.database).add(request.user_id, (conversation or {}).get("id"), recorder.run_id,
                                                    scrub(text)[:2000], steps, model_name, embedding_model, vector)
        return ""
    except Exception as exc:
        logger.info("Workflow example not stored: %s", exc)
        return "error"
