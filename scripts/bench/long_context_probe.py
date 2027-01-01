"""
Long-context probe of the virtual context (engine/agents/virtual_context) against a RUNNING engine.

One chat, three phases, each turn over the HTTP API exactly like the web interface:
  1. facts: the user gives a configuration in a few parts, each with a distinctive value (retry_timeout_ms = 4375);
  2. filler: long pasted documents, turn after turn, until several context windows' worth of text has gone by
     (the block policy trims the first turns out of the window: they live only in the session archive);
  3. questions: one turn per fact ("what was retry_timeout_ms?").

For every question it reports
  - retrieval hit: the value reached the model's request (automatic recall note appended to the turn, or a
    recall_context result) - read from the engine's database (--settings or --database);
  - answer correct: the value is in the final answer;
  - whether the facts turn had really left the window (archived by a trim): otherwise the probe proves nothing.

Usage (the engine must be running; use a staging engine, never a production chat):
    python scripts/bench/long_context_probe.py --engine http://127.0.0.1:8794 --model qwen3.5:4b \
        --settings /path/to/staging/settings.yaml
    python scripts/bench/long_context_probe.py ... --windows 3 --facts 4 --json --keep

Exit code: 0 when every question was answered correctly, 1 otherwise, 2 when the engine is unreachable.
"""

from __future__ import annotations

import argparse
import json
import random
import sqlite3
import sys
import time
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_DIR / "integrations" / "cli"))

from carlegid_cli.client import EngineClient, EngineError, default_engine_url, default_token  # noqa: E402

RECALL_NOTE_PREFIX = "[Recalled from earlier in this session"
FACTS = [
    ("retry_timeout_ms", "4375"),
    ("max_upload_mb", "613"),
    ("cache_shard_count", "29"),
    ("ledger_flush_interval", "917"),
    ("session_cookie_name", "atlas_sid_77"),
    ("audit_retention_days", "403"),
]
CHARS_PER_TOKEN = 3.5
FILLER_TOPICS = ["warehouse logistics", "solar panel maintenance", "medieval trade routes", "coffee roasting",
                 "railway signalling", "bee keeping", "glacier monitoring", "typography history"]


def fact_message(index: int, key: str, value: str) -> str:
    """One part of the configuration per turn (each fact lands in its own archived item)."""
    lines = [f"[atlas.part{index + 1}]"] + [f"option_{index}_{n} = {n * 7}" for n in range(6)]
    lines.insert(3, f"{key} = {value}")
    return (f"Here is part {index + 1} of the configuration file of our 'atlas' service, keep it in mind for later. "
            "For now just reply 'OK'.\n\n```toml\n" + "\n".join(lines) + "\n```")


def filler_message(index: int, tokens: int, rng: random.Random) -> str:
    topic = FILLER_TOPICS[index % len(FILLER_TOPICS)]
    sentences = []
    while len(" ".join(sentences)) < tokens * CHARS_PER_TOKEN:
        sentences.append(f"Note {len(sentences) + 1} on {topic}: measurement {rng.randint(10, 999)} was recorded "
                         f"in batch {rng.randint(1, 99)} and checked against the reference sheet by the second team.")
    return (f"Document {index + 1} of my archive about {topic}. Nothing to do with it now: reply only 'noted'.\n\n"
            + " ".join(sentences))


def question_message(key: str) -> str:
    return (f"In the atlas configuration I gave you at the very beginning of this chat, what is the value of {key}? "
            "Answer with the value only.")


class Probe:
    def __init__(self, args):
        self.args = args
        self.client = EngineClient(args.engine, args.token or default_token(), timeout=60)
        self.database = self._database_path()
        self.events_seen: dict[str, int] = {}

    def _database_path(self) -> Path | None:
        if self.args.database:
            return Path(self.args.database)
        if self.args.settings:
            import yaml
            raw = yaml.safe_load(Path(self.args.settings).read_text(encoding="utf-8")) or {}
            data_dir = Path((raw.get("paths") or {}).get("data_dir") or "data").expanduser()
            # relative to the project folder, as the engine resolves it (engine/core/settings/ resolve_path)
            from engine.storage.task_store_files import chats_file
            root = data_dir if data_dir.is_absolute() else PROJECT_DIR / data_dir
            return chats_file(root)                     # the data folder's own file (the Entity's)
        return None

    def turn(self, conversation_id: str, text: str) -> dict:
        body = {"conversation_id": conversation_id, "message": text, "attachment_ids": [], "model": self.args.model,
                "think": False, "effort": "fast", "language": "en", "computer_access": False, "full_access": False,
                "plan_mode": False, "regenerate": False, "edit_message_id": None}
        answer, errors, tools, usage = [], [], [], {}
        started = time.monotonic()
        for event in self.client.stream_chat(body):
            kind = event.get("type")
            self.events_seen[kind] = self.events_seen.get(kind, 0) + 1
            if kind == "token":
                answer.append(event.get("text") or "")
            elif kind == "error":
                errors.append(str(event.get("message") or event))
            elif kind == "tool_call":
                tools.append(event.get("name"))
            elif kind == "context_usage":
                usage = event
            elif kind == "permission_request" and event.get("request_id"):
                self.client.post(f"/api/permissions/{event['request_id']}", {"decision": "deny"})
        return {"answer": "".join(answer), "errors": errors, "tools": tools, "usage": usage,
                "seconds": round(time.monotonic() - started, 1)}

    # Database checks (read-only)

    def _query(self, sql: str, params: tuple) -> list[sqlite3.Row]:
        if self.database is None or not self.database.exists():
            return []
        connection = sqlite3.connect(f"{self.database.resolve().as_uri()}?mode=ro", uri=True, timeout=10)
        connection.row_factory = sqlite3.Row
        try:
            return connection.execute(sql, params).fetchall()
        except sqlite3.OperationalError:
            return []
        finally:
            connection.close()

    def recalled_in_turn(self, conversation_id: str, question_id: str | None, value: str) -> dict:
        """Did the value reach the model in this turn: a recall step note, or a recall_context result?"""
        if question_id is None:
            return {"note": False, "tool": False}
        seq_rows = self._query("SELECT seq FROM messages WHERE id = ?", (question_id,))
        if not seq_rows:
            return {"note": False, "tool": False}
        seq = seq_rows[0]["seq"]
        later = self._query("SELECT id, role, tool_name, content FROM messages WHERE conversation_id = ? AND seq >= ? "
                            "ORDER BY seq", (conversation_id, seq))
        ids = [row["id"] for row in later]
        notes = self._query(f"SELECT note FROM step_notes WHERE conversation_id = ? AND after_message_id IN "
                            f"({','.join('?' * len(ids))})", (conversation_id, *ids)) if ids else []
        note_hit = any(row["note"].startswith(RECALL_NOTE_PREFIX) and value in row["note"] for row in notes)
        tool_hit = any(row["role"] == "tool" and row["tool_name"] == "recall_context" and value in (row["content"] or "")
                       for row in later)
        return {"note": note_hit, "tool": tool_hit}

    def facts_archived(self, conversation_id: str, facts_id: str | None) -> bool | None:
        if facts_id is None or self.database is None:
            return None
        rows = self._query("SELECT reason FROM vc_items WHERE conversation_id = ? AND source_key = ?",
                           (conversation_id, facts_id))
        return bool(rows) and rows[0]["reason"] == "trimmed"

    def message_ids(self, conversation_id: str) -> list[dict]:
        return self.client.get_conversation(conversation_id).get("messages") or []

    def run(self) -> dict:
        rng = random.Random(7)
        facts = FACTS[: self.args.facts]
        conversation = self.client.create_conversation(model=self.args.model)
        cid = conversation["id"]
        report = {"conversation_id": cid, "model": self.args.model, "turns": [], "questions": []}
        try:
            facts_ids, first = [], {}
            for index, (key, value) in enumerate(facts):
                first = self.turn(cid, fact_message(index, key, value))
                report["turns"].append({"phase": "facts", **first})
                facts_ids.append(next((m["id"] for m in reversed(self.message_ids(cid)) if m["role"] == "user"), None))
            window = int(first["usage"].get("window") or 16384)
            target = int(self.args.windows * window)
            sent, index = 0, 0
            while sent < target and index < self.args.max_filler_turns:
                text = filler_message(index, self.args.filler_tokens, rng)
                outcome = self.turn(cid, text)
                report["turns"].append({"phase": "filler", "seconds": outcome["seconds"], "errors": outcome["errors"],
                                        "usage": outcome["usage"]})
                sent += int(len(text) / CHARS_PER_TOKEN)
                index += 1
                if self.args.verbose:
                    print(f"filler {index}: {sent}/{target} tokens, {outcome['seconds']} s, "
                          f"archived {outcome['usage'].get('archived_items', 0)}", flush=True)
            report["filler_tokens"] = sent
            report["window"] = window
            report["facts_left_the_window"] = [self.facts_archived(cid, fact_id) for fact_id in facts_ids]
            for key, value in facts:
                outcome = self.turn(cid, question_message(key))
                question_id = next((m["id"] for m in reversed(self.message_ids(cid)) if m["role"] == "user"), None)
                retrieval = self.recalled_in_turn(cid, question_id, value)
                entry = {"key": key, "value": value, "answer": outcome["answer"].strip()[:200],
                         "correct": value in outcome["answer"], "retrieval_hit": retrieval["note"] or retrieval["tool"],
                         "via_auto_recall": retrieval["note"], "via_recall_tool": retrieval["tool"],
                         "tools": outcome["tools"], "seconds": outcome["seconds"], "errors": outcome["errors"]}
                report["questions"].append(entry)
                if self.args.verbose:
                    print(json.dumps(entry), flush=True)
        finally:
            if not self.args.keep:
                try:
                    self.client.request("DELETE", f"/api/conversations/{cid}")
                except EngineError:
                    pass
        questions = report["questions"]
        report["retrieval_hit_rate"] = round(sum(q["retrieval_hit"] for q in questions) / max(1, len(questions)), 3)
        report["answer_accuracy"] = round(sum(q["correct"] for q in questions) / max(1, len(questions)), 3)
        report["errors"] = [e for t in report["turns"] for e in t.get("errors", [])] + \
                           [e for q in questions for e in q["errors"]]
        return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Long-context probe of the virtual context (live engine)")
    parser.add_argument("--engine", default=default_engine_url())
    parser.add_argument("--token", default=None)
    parser.add_argument("--model", required=True, help="model of the chat (a small one: the probe takes many turns)")
    parser.add_argument("--settings", help="settings.yaml of the engine (to read its database, read-only)")
    parser.add_argument("--database", help="path of the engine database (alternative to --settings)")
    parser.add_argument("--facts", type=int, default=4, help=f"facts to plant and ask about (1-{len(FACTS)})")
    parser.add_argument("--windows", type=float, default=2.5, help="filler text, in context windows")
    parser.add_argument("--filler-tokens", type=int, default=3500, help="size of each filler message")
    parser.add_argument("--max-filler-turns", type=int, default=40)
    parser.add_argument("--keep", action="store_true", help="keep the chat (default: deleted at the end)")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    args.facts = max(1, min(args.facts, len(FACTS)))
    try:
        report = Probe(args).run()
    except (EngineError, OSError) as exc:
        print(f"Engine not reachable or failed: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, indent=1))
    else:
        print(f"chat {report['conversation_id']} with {report['model']}: {report['filler_tokens']} filler tokens over a "
              f"{report['window']}-token window; facts turns archived by a trim: {report['facts_left_the_window']}")
        for q in report["questions"]:
            print(f"  {q['key']:<24} retrieval {'HIT ' if q['retrieval_hit'] else 'miss'} "
                  f"(auto {q['via_auto_recall']}, tool {q['via_recall_tool']})  answer "
                  f"{'OK   ' if q['correct'] else 'WRONG'} {q['answer'][:60]!r}")
        print(f"retrieval hit rate {report['retrieval_hit_rate']:.0%}, answer accuracy {report['answer_accuracy']:.0%}, "
              f"errors {len(report['errors'])}")
    return 0 if report["answer_accuracy"] == 1.0 and not report["errors"] else 1


if __name__ == "__main__":
    sys.exit(main())
