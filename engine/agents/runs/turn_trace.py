"""
Turn trace: what exactly was sent to the model and what came back, one JSONL file per turn.

    data/traces/<conversation>/<turn>.jsonl

One record per model call (model, options, messages, tools, token counts, durations,
done_reason, tool calls returned) plus events (context almost full, truncated tool calls,
compaction, slow first token). Requests of an agentic turn extend each other (prefix
stability), so a call stores only a hash of its messages, the number of messages shared with
the previous request and the messages after them: the first call of a file is complete and
every request can be rebuilt by replaying the records in order. Tools are stored whole only
when they change. Images are replaced by their hash and size.

The first step call of a turn also says why the backend could or could not continue the previous turn's cached prompt
("prefix_break", I218 P1-8 a): compared with the last request of the same chat, agent label and model in this engine
run (PREFIX_CHATS most recent), {"reasons": [...], "shared": messages kept, "previous": messages of that request}.
Reasons: "none" (the new request extends it), "tools", "system", "num_ctx", "history" (a message before the end
changed: a compaction, a dropped note, an archive index). Without a previous request in memory the cause is named
(engine/agents/runs/prefix_memory.py): "new_chat", "evicted", "model", "label", or "restart" followed by the reasons
against the request saved at the end of the chat's last turn before the restart; "unknown" only when nothing is known.

Setting agent.trace:
    off     never written
    errors  (default) written only for turns with a problem (warnings, truncations, errors, and turns that ended
            badly: step limit, stuck, strategy stop, a check that crashed, claims contradicted by the evidence,
            blocking findings left open)
    always  every turn
agent.trace_sample_every N (I219-17, the external report of 2026-10-25: a sample of problem turns only overstates
the slowness and hides the successful traffic): in "errors" mode one problem-free turn in N is written too, chosen by
its random turn id (unbiased, no state). The first record of every file says why it was written: {"type": "sample",
"reason": "problem" | "sampled" | "always", "every": N}; statistics of a representative sample read "sampled" files
(scripts/bench/trace_stats.py).
Files older than agent.trace_keep_days are deleted, and the oldest ones beyond agent.trace_max_total_mb in total
(checked at most once an hour).
A chat can override the setting (chat menu > Trace: task_store.TaskStore.trace_mode).

Observers (add_observer) receive a compact summary of every model call and every event WHATEVER the mode:
the task store builds the timeline of the Run page from them (engine/agents/runs/task_store/ TaskRecorder).
Tool calls are recorded too (type "tool": name, arguments summary, duration, outcome, output size); observers with
an on_trace_tool(record) method get each one (the OpenTelemetry export, engine/agents/runs/turn_telemetry.py).
Every write ends with a {"type": "phases", ...} record: where the turn's time went so far (waiting, prefill, decode,
tools, overhead: engine/agents/runs/phase_split.py), added up from the calls as they are recorded; the last one of a
file is the turn's.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
import uuid
from collections import OrderedDict
from pathlib import Path
from typing import Any

from engine.agents.runs.phase_split import PhaseTotals, ledger_times
from engine.core.ids import digest  # noqa: F401  (moved down: the same function)

logger = logging.getLogger(__name__)

TRACE_MODES = ("off", "errors", "always")
DEFAULT_MODE = "errors"
# Prompt tokens at or above this share of num_ctx: the beginning of the conversation may be cut by the backend
CONTEXT_FULL_RATIO = 0.95
CLEAN_INTERVAL_S = 3600
# Durations reported by Ollama in the final chunk (nanoseconds)
DURATION_FIELDS = ("total_duration", "load_duration", "prompt_eval_duration", "eval_duration")
TRACE_NAME = re.compile(r"^[A-Za-z0-9_.-]+\.jsonl$")

_last_clean: dict[str, float] = {}
PREFIX_CHATS = 64
# (chat, label, model) -> (tools hash, num_ctx, message digests) of its last step request (prefix_break)
_last_requests: OrderedDict[tuple, tuple[str, Any, tuple[str, ...]]] = OrderedDict()


def normalize_mode(value: Any) -> str:
    """YAML reads a bare `off` as False: booleans are accepted too."""
    if value is False or value is None:
        return "off"
    if value is True:
        return "always"
    text = str(value).strip().lower()
    return text if text in TRACE_MODES else DEFAULT_MODE


def safe_name(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", text or "chat")[:80] or "chat"


def traces_root(settings) -> Path:
    return Path(settings.paths.data_dir) / "traces"




def _messages_hash(sent: list[dict]) -> str:
    """The digest of a whole request, from its messages' own (cached) digests."""
    from engine.llm.residency.prefill_cache import message_digest

    return digest([message_digest(message) for message in sent])


def sanitize_message(message: dict) -> dict:
    """The message as sent, with the base64 images replaced by their hash and length."""
    if not message.get("images"):
        return message
    images = [f"<image sha256:{hashlib.sha256(str(image).encode()).hexdigest()[:16]} {len(str(image))} chars>"
              for image in message["images"]]
    return {**message, "images": images}


def context_almost_full(prompt_tokens: int, num_ctx: int, estimated_tokens: int = 0) -> bool:
    """True when the prompt reached CONTEXT_FULL_RATIO of the window (measured) or exceeds it (estimated)."""
    if not num_ctx:
        return False
    return (prompt_tokens or 0) >= CONTEXT_FULL_RATIO * num_ctx or (estimated_tokens or 0) > num_ctx


def prefix_break(key: tuple, tools_hash: str, num_ctx: Any, sent: list[dict], first: bool,
                 root: Path | None = None) -> dict | None:
    """
    Remembers this step request for its chat; on the turn's first call, why its prefix differs (module docstring).
    root: the traces folder, where the request saved before a restart is read (None = not looked up).
    """
    from engine.agents.runs import prefix_memory
    from engine.llm.residency.prefill_cache import message_digest

    digests = tuple(message_digest(message) for message in sent)
    previous = _last_requests.get(key)
    known = dict(_last_requests) if first and previous is None else {}
    _last_requests[key] = (tools_hash, num_ctx, digests)
    _last_requests.move_to_end(key)
    while len(_last_requests) > PREFIX_CHATS:
        prefix_memory.note_evicted(_last_requests.popitem(last=False)[0])
    if not first:
        return None
    marker: list[str] = []
    if previous is None:
        cause = prefix_memory.unknown_cause(key, sent, known)
        saved = prefix_memory.load(root, key) if cause in ("unknown", "evicted") else None
        if saved is None:
            return {"reasons": [cause], "shared": 0, "previous": 0}
        previous, marker = saved, ["restart" if cause == "unknown" else cause]
    old_tools, old_ctx, old = previous
    shared = common_prefix(list(old), list(digests))
    reasons = (["tools"] if old_tools != tools_hash else []) + (["num_ctx"] if old_ctx != num_ctx else [])
    if shared < len(old):
        reasons.append("system" if shared == 0 and sent and sent[0].get("role") == "system" else "history")
    return {"reasons": marker + (reasons or ["none"]), "shared": shared, "previous": len(old)}


def common_prefix(previous: list[dict], current: list[dict]) -> int:
    count = 0
    for old, new in zip(previous, current):
        if old != new:
            break
        count += 1
    return count


class TurnTrace:
    """Trace of one agentic turn (buffered; written by flush() according to the mode)."""

    def __init__(self, root: Path | None, conversation_id: str, mode: Any = DEFAULT_MODE, keep_days: float = 30,
                 label: str | None = None, max_total_mb: float | None = None, sample_every: int = 0):
        self.mode = normalize_mode(mode)
        self.sample_every = max(0, int(sample_every or 0))
        self.keep_days = keep_days
        self.max_total_mb = max_total_mb
        self.root = Path(root) if root else None
        suffix = f"_{safe_name(label)}" if label else ""
        token = uuid.uuid4().hex[:6]
        self.turn_id = f"{time.strftime('%Y%m%d-%H%M%S')}_{token}{suffix}"
        self.sampled = bool(self.sample_every) and int(token, 16) % self.sample_every == 0   # unbiased: a random id
        self.path = (self.root / safe_name(conversation_id) / f"{self.turn_id}.jsonl") if self.root else None
        self.problems = 0
        self._records: list[dict] = []
        self._written = 0
        self._previous_messages: list[dict] = []
        self._tools_hash: str | None = None
        self._calls = 0
        self._prefix_key = (conversation_id, label or "")
        self._step_calls = 0
        self._step_keys: set[tuple] = set()      # (chat, label, model) of the turn's step requests (remember_prefix)
        self.written = False             # something was written to the file
        self._observers: list[Any] = []
        self._tool_observers: list[Any] = []    # the observers with on_trace_tool (none: a tool call costs nothing)
        self.totals = PhaseTotals()             # where the time went (phase_split.py): sums, whatever the mode
        self.activity: Any = None               # the main turn's activity tracker: its waiting, permission and total
        self.model_waits: Any = None            # the chat turn's ModelWaits: its slow-model time (slow_model_s)

    def add_observer(self, observer: Any) -> None:
        """
        observer.on_trace_call(summary) / observer.on_trace_event(kind, text, problem, data), optionally
        observer.on_trace_tool(record); never raise.
        """
        if observer is not None and observer not in self._observers:
            self._observers.append(observer)
            if callable(getattr(observer, "on_trace_tool", None)):
                self._tool_observers.append(observer)

    def _notify(self, method: str, *args: Any, observers: list[Any] | None = None) -> None:
        for observer in self._observers if observers is None else observers:
            try:
                getattr(observer, method)(*args)
            except Exception as exc:          # an observer must never break a turn
                logger.debug("Trace observer failed: %s", exc)

    @property
    def enabled(self) -> bool:
        from engine.storage.temporary_chat import keeps_nothing      # a temporary chat's turn: never traced
        return self.mode != "off" and self.path is not None and not keeps_nothing()

    def record_call(self, *, model: str, options: dict, messages: list[dict], tools: list[dict] | None,
                    think: Any = None, final: dict | None = None, tool_calls: list[dict] | None = None,
                    content: str = "", thinking: str = "", first_token_s: float | None = None,
                    wall_s: float | None = None, kind: str = "step", error: str = "",
                    prefill_new_tokens: int | None = None) -> dict | None:
        """
        One model call. `final`: the last chunk of the stream (token counts, durations, done_reason).
        prefill_new_tokens: the prompt tokens Ollama really read, the rest came from its cache (None = unknown,
        engine/llm/residency/prefill_cache.py): the first call of a turn with a small value is a warm start.
        """
        last = final or {}
        self.totals.add_call(last.get("prompt_eval_count"), last.get("eval_count"), last, wall_s, prefill_new_tokens)
        if self._observers:
            self._notify("on_trace_call", {
                "kind": kind, "model": model, "num_ctx": (options or {}).get("num_ctx"),
                "prompt_eval_count": last.get("prompt_eval_count"), "eval_count": last.get("eval_count"),
                "done_reason": last.get("done_reason"),
                "durations_ns": {name: last[name] for name in DURATION_FIELDS if name in last},
                "first_token_s": None if first_token_s is None else round(first_token_s, 3),
                "wall_s": None if wall_s is None else round(wall_s, 3), "content_chars": len(content or ""),
                "tool_calls": [c.get("name") for c in tool_calls or []], "error": error,
                "prefill_new_tokens": prefill_new_tokens,
            })
        if not self.enabled:
            return None
        self._calls += 1
        sent = [sanitize_message(m) for m in messages]
        shared = common_prefix(self._previous_messages, sent)
        self._previous_messages = sent
        record: dict[str, Any] = {
            "type": "call", "kind": kind, "call": self._calls, "time": time.time(), "model": model,
            "options": dict(options or {}), "think": think,
            "messages_hash": _messages_hash(sent), "message_count": len(sent),
            "shared_prefix": shared, "messages": sent[shared:],
        }
        tools_hash = digest(tools or [])
        record["tools_hash"] = tools_hash
        if tools_hash != self._tools_hash:
            record["tools"] = tools or []
            self._tools_hash = tools_hash
        if kind == "step":
            self._step_calls += 1
            key = (*self._prefix_key, model)
            broken = prefix_break(key, tools_hash, (options or {}).get("num_ctx"), sent, self._step_calls == 1,
                                  self.root)
            self._step_keys.add(key)
            if broken is not None:
                record["prefix_break"] = broken
        final = final or {}
        record.update({
            "prompt_eval_count": final.get("prompt_eval_count"), "eval_count": final.get("eval_count"),
            "done_reason": final.get("done_reason"),
            "durations_ns": {name: final[name] for name in DURATION_FIELDS if name in final},
            "first_token_s": None if first_token_s is None else round(first_token_s, 3),
            "wall_s": None if wall_s is None else round(wall_s, 3),
            "content_chars": len(content or ""), "thinking_chars": len(thinking or ""),
            "tool_calls": tool_calls or [],
        })
        if prefill_new_tokens is not None:
            record["prefill_new_tokens"] = prefill_new_tokens
        if error:
            record["error"] = error
            self.problems += 1
        self._records.append(record)
        return record

    def event(self, kind: str, text: str = "", problem: bool = True, **data: Any) -> None:
        """A noteworthy fact of the turn; problem=True makes the turn be written in "errors" mode."""
        self._notify("on_trace_event", kind, str(text), problem, data)
        if not self.enabled:
            return
        self._records.append({"type": "event", "kind": kind, "time": time.time(), "text": str(text), **data})
        if problem:
            self.problems += 1

    def tool(self, name: str, arguments: Any, ok: bool, duration_s: float | None, output_chars: int,
             denied: bool = False) -> None:
        """One tool call of the turn (written with the model calls; never a "problem" by itself)."""
        self.totals.add_tool(name, duration_s)
        if self._tool_observers:
            self._notify("on_trace_tool", {"name": name, "arguments": arguments, "ok": ok, "denied": denied,
                                           "duration_s": duration_s, "output_chars": output_chars},
                         observers=self._tool_observers)
        if not self.enabled:
            return
        text = json.dumps(arguments, ensure_ascii=False, default=str)
        self._records.append({"type": "tool", "time": time.time(), "name": name,
                              "arguments": text if len(text) <= 600 else text[:600] + "…", "ok": ok, "denied": denied,
                              "duration_s": None if duration_s is None else round(duration_s, 3),
                              "output_chars": output_chars})

    def phases(self) -> dict:
        """Where the turn's time went so far (engine/agents/runs/phase_split.py)."""
        slow = getattr(self.model_waits, "slow", None)
        return self.totals.summary(**ledger_times(self.activity), slow_model_s=slow() if callable(slow) else None)

    def should_write(self) -> bool:
        return self.enabled and (self.mode == "always" or self.problems > 0 or self.sampled)

    def reason(self) -> str:
        return "always" if self.mode == "always" else ("problem" if self.problems > 0 else "sampled")

    def remember_prefix(self) -> None:
        """The turn's last step request per model, saved for the first turn after a restart (prefix_memory.py)."""
        from engine.agents.runs import prefix_memory

        for key in self._step_keys:
            entry = _last_requests.get(key)
            if entry is not None:
                try:
                    prefix_memory.save(self.root, key, entry)
                except Exception as exc:                 # a diagnosis: never a turn's failure
                    logger.debug("Last request of %s not saved: %s", key, exc)
        self._step_keys.clear()

    def flush(self) -> Path | None:
        """Appends the records not written yet (if the mode wants this turn). Never raises."""
        if self.enabled and self._step_keys:
            self.remember_prefix()
        if not self.should_write() or self._written >= len(self._records):
            return self.path if self.written else None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as handle:
                if not self.written:                     # why this file exists: a representative sample or not
                    head = {"type": "sample", "time": time.time(), "reason": self.reason(), "every": self.sample_every}
                    handle.write(json.dumps(head) + "\n")
                for record in self._records[self._written:]:
                    handle.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
                handle.write(json.dumps({"type": "phases", "time": time.time(), **self.phases()}) + "\n")
            self._written = len(self._records)
            # Written records are no longer needed in memory (the last request stays for the diff)
            self._records, self._written = [], 0
            if not self.written:                         # the line carries the turn's log ids (log_context.py)
                logger.info("Turn trace %s written", self.turn_id)
            self.written = True
        except OSError as exc:
            logger.warning("Turn trace not written: %s", exc)
            return None
        clean_old_traces(self.root, self.keep_days, max_total_mb=self.max_total_mb)
        return self.path


def clean_old_traces(root: Path | None, keep_days: float, force: bool = False, max_total_mb: float | None = None) -> int:
    """
    Deletes trace files older than keep_days, then the oldest ones while all the traces together exceed
    max_total_mb (None / 0 = no size cap). At most once per CLEAN_INTERVAL_S. Returns how many were deleted.
    """
    if root is None or ((not keep_days or keep_days <= 0) and not max_total_mb):
        return 0
    key = str(root)
    now = time.time()
    if not force and now - _last_clean.get(key, 0) < CLEAN_INTERVAL_S:
        return 0
    _last_clean[key] = now
    removed = 0
    limit = now - keep_days * 86400 if keep_days and keep_days > 0 else None
    try:
        folders = [p for p in Path(root).iterdir() if p.is_dir()]
    except OSError:
        return 0
    kept: list[tuple[float, int, Path]] = []
    for folder in folders:
        for file in folder.glob("*.jsonl"):
            try:
                info = file.stat()
                if limit is not None and info.st_mtime < limit:
                    file.unlink()
                    removed += 1
                else:
                    kept.append((info.st_mtime, info.st_size, file))
            except OSError:
                pass
    if max_total_mb and max_total_mb > 0:
        total, cap = sum(size for _, size, _ in kept), max_total_mb * 2**20
        for _, size, file in sorted(kept, key=lambda item: item[0]):     # oldest first
            if total <= cap:
                break
            try:
                file.unlink()
                removed += 1
                total -= size
            except OSError:
                pass
    for folder in folders:
        try:
            if not any(folder.iterdir()):
                folder.rmdir()
        except OSError:
            pass
    if removed:
        logger.info("Old turn traces deleted: %d", removed)
    return removed


def list_traces(root: Path, conversation_id: str) -> list[dict]:
    """Trace files of a chat, newest first."""
    folder = Path(root) / safe_name(conversation_id)
    if not folder.is_dir():
        return []
    items = []
    for file in folder.glob("*.jsonl"):
        try:
            info = file.stat()
        except OSError:                                  # deleted meanwhile (cleanup), or a broken link
            continue
        items.append({"name": file.name, "size": info.st_size, "modified": info.st_mtime})
    return sorted(items, key=lambda item: (item["modified"], item["name"]), reverse=True)


def trace_file(root: Path, conversation_id: str, name: str) -> Path | None:
    """The trace file `name` of a chat ("latest" = the newest), only inside its folder."""
    if name == "latest":
        items = list_traces(root, conversation_id)
        return Path(root) / safe_name(conversation_id) / items[0]["name"] if items else None
    if not TRACE_NAME.match(name or ""):
        return None
    path = Path(root) / safe_name(conversation_id) / name
    return path if path.is_file() else None


TIMELINE_DROPPED = ("messages", "tools")           # the prompts: in the file, never in the timeline
MAX_TIMELINE_RECORDS = 5000


def timeline(path: Path) -> list[dict]:
    """The records of a trace file without the prompts (calls, tools, events, timings, options and seed): S4's view."""
    records: list[dict] = []
    with Path(path).open(encoding="utf-8") as handle:
        for line in handle:
            try:
                record = json.loads(line)
            except ValueError:                           # a line cut by a crash while writing
                continue
            if isinstance(record, dict):
                records.append({key: value for key, value in record.items() if key not in TIMELINE_DROPPED})
            if len(records) >= MAX_TIMELINE_RECORDS:
                break
    return records


def rebuild_requests(path: Path) -> list[list[dict]]:
    """The messages of every call of a trace file, rebuilt from the diffs (diagnostics and tests)."""
    requests, previous = [], []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        record = json.loads(line)
        if record.get("type") != "call":
            continue
        current = previous[:record["shared_prefix"]] + record["messages"]
        requests.append(current)
        previous = current
    return requests


def read_records(path: Path, limit: int = 5000) -> list[dict]:
    """The records of a trace file (unreadable lines are skipped). Never raises."""
    records = []
    try:
        with Path(path).open(encoding="utf-8") as handle:
            for line in handle:
                if len(records) >= limit:
                    break
                try:
                    records.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        return []
    return records


def traces_in_window(root: Path, conversation_id: str, start: float, end: float | None) -> list[str]:
    """
    Trace files of the chat written by a turn that ran between `start` and `end` (epoch seconds): a file belongs
    to the turn when its first record falls in the window (used for old turns, whose run did not list them).
    """
    folder = Path(root) / safe_name(conversation_id)
    if not folder.is_dir():
        return []
    names = []
    for file in sorted(folder.glob("*.jsonl")):
        first = read_records(file, limit=1)
        moment = first[0].get("time") if first else None
        if isinstance(moment, (int, float)) and moment >= start - 1 and (end is None or moment < end):
            names.append(file.name)
    return names
