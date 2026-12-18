"""
What a turn showed, compact and comparable (SG-4): built from the turn's messages and its run record, kept in a replay
record and in a pinned case (so a case still compares after its chat is gone). Plain JSON:

  {"conversation_id", "message_id", "answer_id", "model", "status",
   "answer": text of the turn's answers (capped),
   "tools": [{"name", "arguments": canonical JSON (capped), "signature", "ok", "denied"}],
   "files": [{"id", "name", "kind", "url", "path", "size", "exists"}],      the files the turn made (not the request's)
   "timings": {"first_token_s", "total_s"}, "tokens": {"prompt", "output"},
   "problems": {"denied", "tool_errors", "errors", "problem_decisions", "repairs"},
   "visual": [scores 1-5 of the visual check's looks], "checks": [{"kind", "status"}],
   "receipts": {"ok", "failed"}}

Every value comes from what the engine already recorded (messages, their stats, the task store's events); nothing is
recomputed or asked of a model.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

from engine.agents.replay.turn_source import FoundTurn
from engine.agents.runs.task_store.common import action_signature

MAX_ANSWER_CHARS = 20_000
MAX_ARGUMENT_CHARS = 600
MAX_TOOLS = 60
MAX_FILES = 30
CHECK_CARDS = ("verification", "delivery_report")


def file_facts(path: str) -> dict[str, Any]:
    """{"size", "exists"} of a file on disk (a missing file: size 0)."""
    try:
        return {"size": Path(path).stat().st_size, "exists": True}
    except OSError:
        return {"size": 0, "exists": False}


# --------------------------------------------------------------------------- #
# The parts
# --------------------------------------------------------------------------- #

def _tools(turn: FoundTurn) -> list[dict[str, Any]]:
    events = {e.get("call_id"): e for e in turn.events if e.get("kind") == "tool"}
    results = {m.get("tool_call_id"): m for m in turn.messages if m["role"] == "tool"}
    tools = []
    for answer in turn.answers:
        for call in answer.get("tool_calls") or []:
            name, arguments = str(call.get("name") or ""), call.get("arguments") or {}
            event, result = events.get(call.get("id")) or {}, results.get(call.get("id")) or {}
            ok = event["ok"] if "ok" in event else result.get("tool_ok")
            tools.append({"name": name, "signature": action_signature(name, arguments),
                          "arguments": json.dumps(arguments, ensure_ascii=False, sort_keys=True,
                                                  default=str)[:MAX_ARGUMENT_CHARS],
                          "ok": ok, "denied": bool(event.get("denied"))})
    return tools[:MAX_TOOLS]


def _files(turn: FoundTurn, facts: Callable[[str], dict]) -> list[dict[str, Any]]:
    seen, files = set(), []
    for message in turn.messages:
        if message["role"] not in ("assistant", "tool"):
            continue
        for item in message.get("attachments") or []:
            if not isinstance(item, dict) or not item.get("path"):
                continue                               # a card: never assumed to be a file
            key = item.get("id") or item["path"]
            if key in seen:
                continue
            seen.add(key)
            files.append({"id": item.get("id"), "name": item.get("name") or Path(str(item["path"])).name,
                          "kind": item.get("kind") or "", "url": item.get("url") or "", "path": str(item["path"]),
                          **facts(str(item["path"]))})
    return files[:MAX_FILES]


def _turn_stats(turn: FoundTurn) -> dict[str, Any]:
    for answer in reversed(turn.answers):
        stats = (answer.get("stats") or {}).get("turn")
        if isinstance(stats, dict):
            return stats
    return {}


def _timings(turn: FoundTurn) -> dict[str, Any]:
    calls = [e for e in turn.events if e.get("kind") == "model_call" and e.get("call_kind", "step") == "step"]
    first = next((e.get("first_token_s") for e in calls if e.get("first_token_s") is not None), None)
    total = _turn_stats(turn).get("elapsed_s")
    return {"first_token_s": round(float(first), 2) if first is not None else None,
            "total_s": round(float(total), 1) if total is not None else None}


def _tokens(turn: FoundTurn) -> dict[str, Any]:
    calls = [e for e in turn.events if e.get("kind") == "model_call"]
    prompt = sum(int(e.get("prompt_tokens") or 0) for e in calls)
    output = sum(int(e.get("eval_tokens") or 0) for e in calls) or _turn_stats(turn).get("output_tokens")
    return {"prompt": prompt or None, "output": int(output) if output else None}


def _decisions(turn: FoundTurn) -> list[dict]:
    return [e for e in turn.events if e.get("kind") == "decision"]


def _problems(turn: FoundTurn, tools: list[dict]) -> dict[str, int]:
    decisions = _decisions(turn)
    return {"denied": sum(1 for t in tools if t["denied"]),
            "tool_errors": sum(1 for t in tools if t["ok"] is False and not t["denied"]),
            "errors": sum(1 for e in turn.events if e.get("kind") == "error"),
            "problem_decisions": sum(1 for d in decisions if d.get("problem")),
            "repairs": sum(1 for d in decisions if "repair" in str(d.get("type") or ""))}


def _checks(turn: FoundTurn) -> list[dict[str, Any]]:
    checks = []
    for answer in turn.answers:
        for card in answer.get("attachments") or []:
            if not isinstance(card, dict) or card.get("kind") not in CHECK_CARDS:
                continue
            status = card.get("status") if card["kind"] == "verification" else (card.get("tests") or {}).get("status")
            if status:
                checks.append({"kind": card["kind"], "status": str(status)})
    return checks


def _receipts(turn: FoundTurn) -> dict[str, int]:
    """Effect receipts (SG-2) when the turn recorded them as decisions: a failed probe is a problem decision."""
    receipts = [d for d in _decisions(turn) if "receipt" in str(d.get("type") or "")]
    return {"ok": sum(1 for d in receipts if not d.get("problem")), "failed": sum(1 for d in receipts if d.get("problem"))}


def _status(turn: FoundTurn, answer: str) -> str:
    if turn.run and turn.run.get("status"):
        return str(turn.run["status"])
    return "finished" if answer.strip() else "unknown"


# --------------------------------------------------------------------------- #
# The snapshot
# --------------------------------------------------------------------------- #

def snapshot(turn: FoundTurn, facts: Callable[[str], dict] = file_facts) -> dict[str, Any]:
    """The compact, comparable view of a turn (module docstring). facts: the size / existence of a made file."""
    answer = "\n\n".join(str(m.get("content") or "").strip() for m in turn.answers if str(m.get("content") or "").strip())
    tools = _tools(turn)
    last = next((m for m in reversed(turn.answers) if str(m.get("content") or "").strip()), None) or \
        (turn.answers[-1] if turn.answers else None)
    visual = [int(d["score"]) for d in _decisions(turn)
              if d.get("type") == "visual_check" and isinstance(d.get("score"), (int, float))]
    return {
        "conversation_id": turn.conversation["id"], "message_id": turn.start["id"],
        "answer_id": last["id"] if last else None,
        "model": (last or {}).get("model") or (turn.run or {}).get("model"),
        "status": _status(turn, answer), "answer": answer[:MAX_ANSWER_CHARS], "tools": tools,
        "files": _files(turn, facts), "timings": _timings(turn), "tokens": _tokens(turn),
        "problems": _problems(turn, tools), "visual": visual, "checks": _checks(turn), "receipts": _receipts(turn),
    }
