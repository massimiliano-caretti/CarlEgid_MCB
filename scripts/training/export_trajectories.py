"""
Export CarlEgid's own SUCCESSFUL coding turns as chat-format JSONL for optional LoRA fine-tuning
(scripts/training/train_lora.py). Opt-in: nothing is written without --opt-in, and nothing runs automatically; the
owner's OK of every export is recorded (consents.jsonl: date, what, counts) and the data follows decision D110.

Source: the conversation database (data/chat_history.sqlite3, opened READ-ONLY): the task store (task_runs /
task_state / task_events, engine/agents/runs/task_store/) says which turns succeeded; the messages table holds the turn
itself (user request, assistant steps with their tool calls, tool results, final answer). Restore points undone by
the user are read from data/checkpoints/<chat>/reverts.json (engine/coding/workspace/checkpoints.py). Reading and
the success filter: trajectory_source.py.

A turn is exported only when ALL hold (the reason of every exclusion is counted in the summary):
  - coding turn, status "finished" (not step limit, stuck, stopped, crashed, a question...)
  - owner data only: the chat belongs to the owner (no account = the person at this computer, or an admin account);
    network users' chats are never exported; temporary chats are skipped
  - verification passed: the turn's evidence says tests passed after the last edit (or, without a verification
    record, the last test run came after the last edit and passed); no blocking verification finding; the claim
    check found no contradicted claim
  - no denied permission in the turn
  - the user did not revert it (its restore point was not undone) and did not rate the answer "down"
  - at least one tool call (a trajectory, not a plain answer)
  - not in a chat marked sensitive (health, psychology, finance, legal, security: trajectory_filters.py), no
    security finding in its verification, not a coding-bench task (by task id and by prompt hash), not part of the
    frozen evaluation set (frozen_holdout.py); personal / self turns never (coding turns only)

Format: one JSON object per line, {"id", "messages", "tools", "meta"}; messages use the OpenAI / Hugging Face chat
schema (assistant "tool_calls": [{"type": "function", "function": {"name", "arguments": {...}}}], "tool" messages
with "name" and "tool_call_id"), so train_lora.py renders them with the BASE MODEL'S OWN chat template
(tokenizer.apply_chat_template(messages, tools=...)): the tool calls end up in that model's native format.
"tools" holds the schemas of the tools the turn used.

Privacy: every string goes through the secret scanner (engine/coding/verification/security/secret_scan.py
mask_secrets), the home folder is replaced by "~" (--keep-paths keeps it), then the personal data is masked
(engine/security/privacy/pii.py: e-mails, phones, IBAN, fiscal codes, the names of the accounts, contacts and
memories); long tool outputs are cut (--max-tool-chars). Exact duplicates are dropped. Train / validation split by
chat (no chat on both sides), then near duplicates across the split are removed (trajectory_dataset.py, MinHash).
Output: data/training/trajectories/{train,validation}.jsonl + manifest.json + DATASET_CARD.md + consents.jsonl
(+ sample.md: 5 examples on the first export, --sample N) and, once, the frozen evaluation set
data/training/frozen_evaluation/ (gitignored data folder). Dataset version = sha256 of train + validation.

Usage:
    python scripts/training/export_trajectories.py --opt-in
    python scripts/training/export_trajectories.py --opt-in --since 2026-09-01 --validation-share 0.1 --out data/training/t1
    python scripts/training/export_trajectories.py --opt-in --dry-run           # counts and exclusion reasons only
    python scripts/training/export_trajectories.py --opt-in --dry-run --sample 5   # read 5 examples, write nothing
"""

from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
import re
import sqlite3
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROJECT_DIR = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(PROJECT_DIR), str(Path(__file__).resolve().parent)]
from engine.coding.verification.security.secret_scan import mask_secrets   # noqa: E402
from engine.security.privacy.pii import PiiRedactor                         # noqa: E402
from frozen_holdout import FrozenSet, FrozenSetExists, select_holdout, write_frozen_set  # noqa: E402
from trajectory_dataset import (CONSENTS, SAMPLE, TRAIN, VALIDATION, dataset_version, drop_leaks,  # noqa: E402
                                file_sha256, first_export, owner_only, record_consent, sample_text, write_card)
from trajectory_filters import BENCH_DIR, BenchIndex, known_people, security_findings, sensitive_chats  # noqa: E402
from trajectory_source import (json_or, open_readonly, owner_accounts, rejection, reverts_of, run_events,  # noqa: E402
                               run_state, table_columns, turn_rows, was_reverted, verified)  # noqa: F401 (re-exported)

DEFAULT_OUT = PROJECT_DIR / "data" / "training" / "trajectories"
FORMAT = "carlegid-trajectories"
VERSION = 1
MAX_TOOL_CHARS = 4000
SYSTEM_CHOICES = ("coding", "none")
FIRST_SAMPLE = 5                         # examples shown to the owner on the first export into a folder
WHAT = ("the owner's own coding turns that passed their tests (D110): secrets and personal data masked; sensitive "
        "chats, security findings, coding-bench tasks and the frozen evaluation set left out")
FILTERS = ("owner's coding turns only (network users, temporary chats, personal / self turns never)",
           "finished, verified (tests passed after the last edit), no blocking finding, no contradicted claim",
           "no denied permission, not reverted, not rated down, at least one tool call",
           "chats marked sensitive (health, psychology, finance, legal, security) and security findings excluded",
           "coding-bench tasks excluded by task id and by prompt hash",
           "secrets masked, home folder -> ~, e-mails / phones / IBAN / fiscal codes / known names masked",
           "exact duplicates dropped; near duplicates across train / validation and against the frozen set removed",
           "the frozen evaluation set (held-out chats) never in train / validation")


@dataclass
class ExportOptions:
    validation_share: float = 0.1
    seed: int = 0
    max_tool_chars: int = MAX_TOOL_CHARS
    keep_paths: bool = False
    system: str = "coding"                   # coding = CarlEgid's CODING_MODE prompt; none = no system message
    since: str | None = None                 # ISO date: only turns started on or after it
    include_thinking: bool = False
    redact_pii: bool = True
    names: tuple[str, ...] = ()              # more names to mask, beyond the accounts, contacts and memories
    bench_dir: str | None = str(BENCH_DIR)   # coding-bench tasks to leave out (None: none)
    frozen_dir: str | None = None            # the frozen evaluation set (None: not used)
    holdout_share: float = 0.1               # chats held out when the frozen set is first written


@dataclass
class ExportResult:
    examples: list[dict] = field(default_factory=list)
    excluded: dict[str, int] = field(default_factory=dict)
    secrets_masked: int = 0
    duplicates: int = 0
    pii_masked: dict[str, int] = field(default_factory=dict)
    leaks_removed: dict[str, dict[str, int]] = field(default_factory=dict)
    holdout: list[dict] = field(default_factory=list)     # the frozen set to write now (first export only)
    frozen: Any = None                                     # the frozen set already written (FrozenSet)
    bench_reference: list[dict] = field(default_factory=list)

    def exclude(self, reason: str) -> None:
        self.excluded[reason] = self.excluded.get(reason, 0) + 1


# --------------------------------------------------------------------------- #
# Conversion and scrubbing
# --------------------------------------------------------------------------- #

class Scrubber:
    def __init__(self, keep_paths: bool = False, home: str | None = None, redactor: PiiRedactor | None = None):
        self.keep_paths = keep_paths
        self.redactor = redactor
        self.home = home if home is not None else str(Path.home())
        # The home folder as a whole path component: /home/max must not turn /home/maxwell into "~well"
        self._home = re.compile(re.escape(self.home) + r"(?![\w.-])") if self.home and len(self.home) > 1 else None
        self.hits = 0

    def text(self, value: str) -> str:
        masked, hits = mask_secrets(value)
        self.hits += len(hits)
        if not self.keep_paths and self._home is not None:
            masked = self._home.sub("~", masked)
        return self.redactor.text(masked) if self.redactor is not None else masked

    def any(self, value: Any) -> Any:
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, list):
            return [self.any(v) for v in value]
        if isinstance(value, dict):
            return {k: self.any(v) for k, v in value.items()}
        return value


def _cut(text: str, limit: int) -> str:
    if limit <= 0 or len(text) <= limit:
        return text
    head = limit * 2 // 3
    return f"{text[:head]}\n[... {len(text) - limit} characters omitted ...]\n{text[-(limit - head):]}"


def to_chat(rows: list, options: ExportOptions) -> tuple[list[dict], list[str]]:
    """(messages in the chat schema, names of the tools called)."""
    messages: list[dict] = []
    used: list[str] = []
    for row in rows:
        role = row["role"]
        if role == "user":
            messages.append({"role": "user", "content": row["content"] or ""})
        elif role == "assistant":
            message: dict[str, Any] = {"role": "assistant", "content": row["content"] or ""}
            if options.include_thinking and row["thinking"]:
                message["reasoning_content"] = row["thinking"]
            calls = json_or(row["tool_calls"], []) or []
            if calls:
                message["tool_calls"] = []
                for call in calls:
                    arguments = call.get("arguments")
                    if isinstance(arguments, str):
                        arguments = json_or(arguments, {"raw": arguments})
                    message["tool_calls"].append({"id": call.get("id") or "", "type": "function",
                                                  "function": {"name": call.get("name") or "",
                                                               "arguments": arguments or {}}})
                    if call.get("name") and call["name"] not in used:
                        used.append(call["name"])
            messages.append(message)
        elif role == "tool":
            messages.append({"role": "tool", "name": row["tool_name"] or "", "tool_call_id": row["tool_call_id"] or "",
                             "content": _cut(row["content"] or "", options.max_tool_chars)})
    return messages, used


def tool_schemas(names: list[str]) -> list[dict]:
    """Schemas of the named tools from the registry ([] when it cannot be loaded)."""
    try:
        from engine.tools.framework.registry import default_tools
        known = {tool.name: tool for tool in default_tools()}
    except Exception:
        return []
    return [known[name].schema() for name in names if name in known]


def system_prompt(choice: str) -> str:
    if choice == "none":
        return ""
    from engine.agents.prompts.prompts import CODING_MODE
    return CODING_MODE


def example_digest(messages: list[dict]) -> str:
    body = [m for m in messages if m["role"] != "system"]
    normalized = json.dumps([{k: v for k, v in m.items() if k not in ("id", "tool_call_id")} for m in body],
                            sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def is_validation(conversation_id: str, share: float, seed: int) -> bool:
    """Deterministic split by chat: every turn of a chat is on the same side."""
    if share <= 0:
        return False
    digest = hashlib.sha256(f"{seed}:{conversation_id}".encode()).hexdigest()
    return int(digest[:8], 16) / 0xFFFFFFFF < share


# --------------------------------------------------------------------------- #
# Collection: the turns that may train the model, scrubbed
# --------------------------------------------------------------------------- #

def _turn_exclusion(run: dict, chat: dict, conn: sqlite3.Connection, data_dir: Path, owners: set[str],
                    sensitive: dict[str, list[str]]) -> tuple[str | None, dict, list]:
    """(reason the turn is left out or None, its state, its message rows)."""
    if not run.get("coding"):
        return "not_coding", {}, []                          # personal / self turns: never
    state, events = run_state(conn, run["id"]), run_events(conn, run["id"])
    rows = turn_rows(conn, run["conversation_id"], run["request_seq"]) if run.get("request_seq") else []
    final = next((r for r in reversed(rows) if r["role"] == "assistant"), None)
    reason = rejection(run, chat, state, events, reverts_of(data_dir, run["conversation_id"]), owners,
                       final["feedback"] if final is not None else None)
    if reason is None and run["conversation_id"] in sensitive:
        reason = "sensitive_chat"
    if reason is None and security_findings(state):
        reason = "security_findings"
    if reason is None and not rows:
        reason = "messages_missing"
    return reason, state, rows


def collect(database: Path, data_dir: Path, options: ExportOptions) -> ExportResult:
    result = ExportResult()
    system = system_prompt(options.system)
    bench = BenchIndex.load(Path(options.bench_dir)) if options.bench_dir else BenchIndex([])
    result.frozen = FrozenSet.load(Path(options.frozen_dir) if options.frozen_dir else None)
    seen: set[str] = set()
    schema_cache: dict[tuple, list[dict]] = {}
    conn = open_readonly(database)
    try:
        owners = owner_accounts(conn)
        redactor = PiiRedactor([*known_people(conn), *options.names]) if options.redact_pii else None
        scrubber = Scrubber(options.keep_paths, redactor=redactor)
        sensitive = sensitive_chats(conn)
        temporary = "c.temporary" if "temporary" in table_columns(conn, "conversations") else "0"
        sql = (f"SELECT r.*, c.user_id AS chat_user_id, {temporary} AS chat_temporary FROM task_runs r "
               "JOIN conversations c ON c.id = r.conversation_id")
        params: tuple = ()
        if options.since:
            sql += " WHERE r.started_at >= ?"
            params = (options.since,)
        for row in conn.execute(sql + " ORDER BY r.started_at", params).fetchall():
            run = dict(row)
            chat = {"user_id": run.pop("chat_user_id"), "temporary": bool(run.pop("chat_temporary"))}
            reason, state, rows = _turn_exclusion(run, chat, conn, data_dir, owners, sensitive)
            if reason:
                result.exclude(reason)
                continue
            messages, used = to_chat(rows, options)
            if not used:
                result.exclude("no_tool_calls")
                continue
            if not (messages[-1]["role"] == "assistant" and messages[-1]["content"].strip()):
                result.exclude("no_final_answer")
                continue
            if bench.match(messages):
                result.exclude("bench_task")
                continue
            messages = scrubber.any(messages)
            if system:
                messages = [{"role": "system", "content": system}] + messages
            digest = example_digest(messages)
            if digest in seen:
                result.duplicates += 1
                continue
            seen.add(digest)
            key = tuple(used)
            if key not in schema_cache:
                schema_cache[key] = tool_schemas(used)
            example = {
                "id": digest[:16], "messages": messages, "tools": schema_cache[key],
                "meta": {"conversation": hashlib.sha256(run["conversation_id"].encode()).hexdigest()[:12],
                         "sha256": digest, "model": run.get("model"), "steps": run.get("steps"),
                         "started_at": run.get("started_at"),
                         "validation": is_validation(run["conversation_id"], options.validation_share, options.seed)},
            }
            if result.frozen is not None and result.frozen.excludes(example):
                result.exclude("frozen_evaluation")
                continue
            result.examples.append(example)
    finally:
        conn.close()
    result.secrets_masked = scrubber.hits
    result.pii_masked = dict(redactor.counts) if redactor is not None else {}
    _hold_out_and_check_leaks(result, options, bench)
    return result


def _hold_out_and_check_leaks(result: ExportResult, options: ExportOptions, bench: BenchIndex) -> None:
    """The frozen set's chats held out (first export only), then near duplicates removed: frozen set / export and
    train / validation (the chat split alone does not stop two near-identical trajectories leaking)."""
    if options.frozen_dir and result.frozen is None:
        result.holdout = select_holdout(result.examples, options.holdout_share)
        held = {e["meta"]["sha256"] for e in result.holdout}
        result.examples = [e for e in result.examples if e["meta"]["sha256"] not in held]
        result.bench_reference = bench.reference()
    reference = result.frozen.examples if result.frozen is not None else result.holdout
    if reference:
        result.examples, result.leaks_removed["frozen_evaluation"] = drop_leaks(reference, result.examples)
    train = [e for e in result.examples if not e["meta"]["validation"]]
    validation, result.leaks_removed["train / validation"] = drop_leaks(
        train, [e for e in result.examples if e["meta"]["validation"]])
    result.examples = train + validation


# --------------------------------------------------------------------------- #
# Writing: the frozen set (once), the split, the sample, the manifest, the consent and the card
# --------------------------------------------------------------------------- #

def _frozen_summary(result: ExportResult, options: ExportOptions) -> dict:
    if result.holdout:
        written = write_frozen_set(Path(options.frozen_dir), result.holdout, result.bench_reference)
        return written.summary("written by this export")
    if result.frozen is not None:
        return result.frozen.summary(f"kept (written {result.frozen.manifest.get('created')})")
    return {"status": "not written yet" if options.frozen_dir else "not used", "chats": 0, "examples": 0}


def _owner() -> str:
    try:
        return getpass.getuser()
    except Exception:
        return "unknown"


def write_export(result: ExportResult, out_dir: Path, options: ExportOptions, database: Path,
                 sample: int = 0) -> dict:
    frozen = _frozen_summary(result, options)               # first: a refused overwrite stops before any file
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(out_dir, 0o700)                         # owner-only data
    except OSError:
        pass
    train = [e for e in result.examples if not e["meta"]["validation"]]
    validation = [e for e in result.examples if e["meta"]["validation"]]
    files = {}
    for name, items in ((TRAIN, train), (VALIDATION, validation)):
        path = out_dir / name
        path.write_text("".join(json.dumps(item, ensure_ascii=False) + "\n" for item in items), encoding="utf-8")
        owner_only(path)
        files[name] = file_sha256(path)
    if sample > 0:
        (out_dir / SAMPLE).write_text(sample_text(result.examples, sample, options.seed), encoding="utf-8")
        owner_only(out_dir / SAMPLE)
        files[SAMPLE] = file_sha256(out_dir / SAMPLE)
    created = datetime.now(timezone.utc).isoformat(timespec="seconds")
    version = dataset_version(out_dir)
    counts = {"train": len(train), "validation": len(validation), "excluded": result.excluded,
              "duplicates": result.duplicates, "secrets_masked": result.secrets_masked,
              "pii_masked": result.pii_masked, "leaks_removed": result.leaks_removed,
              "frozen_evaluation_examples": frozen.get("examples", 0)}
    consent = {"at": created, "opt_in": True, "by": _owner(), "what": WHAT, "database": str(database),
               "out": str(out_dir), "counts": counts, "dataset_version": version,
               "sample": SAMPLE if sample > 0 else None}
    manifest = {"format": FORMAT, "version": VERSION, "created": created, "database": str(database),
                **{key: counts[key] for key in ("train", "validation", "excluded", "duplicates", "secrets_masked",
                                                "pii_masked", "leaks_removed")},
                "dataset_version": version, "files": files, "filters": list(FILTERS),
                "frozen_evaluation": frozen, "consent": consent,
                "options": {**vars(options), "names": len(options.names)}}         # the names: counted, never written
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    record_consent(out_dir, consent)
    write_card(out_dir, train, validation, manifest)
    return manifest


# --------------------------------------------------------------------------- #
# Command line
# --------------------------------------------------------------------------- #

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Export successful CarlEgid coding turns for LoRA fine-tuning (opt-in)")
    parser.add_argument("--opt-in", action="store_true", help="required: you agree to export your own chats to a local file")
    parser.add_argument("--database", help="conversation database (default: from the settings)")
    parser.add_argument("--data-dir", help="data folder (restore points; default: from the settings)")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="output folder")
    parser.add_argument("--frozen-dir", help="frozen evaluation set (default: <data folder>/training/frozen_evaluation)")
    parser.add_argument("--bench-dir", default=str(BENCH_DIR), help="coding-bench tasks never exported (bench/)")
    parser.add_argument("--validation-share", type=float, default=0.1)
    parser.add_argument("--holdout-share", type=float, default=0.1, help="chats held out when the frozen set is written")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--since", help="only turns started on or after this ISO date")
    parser.add_argument("--max-tool-chars", type=int, default=MAX_TOOL_CHARS, help="tool outputs cut beyond this (0 = never)")
    parser.add_argument("--keep-paths", action="store_true", help="keep the home folder in paths (default: '~')")
    parser.add_argument("--name", action="append", default=[], help="one more name to mask (repeatable)")
    parser.add_argument("--system", choices=SYSTEM_CHOICES, default="coding", help="system message of the examples")
    parser.add_argument("--include-thinking", action="store_true", help="keep the model's reasoning (reasoning_content)")
    parser.add_argument("--sample", type=int, help=f"examples to read in sample.md (default {FIRST_SAMPLE} on the "
                                                   "first export into the folder, else 0)")
    parser.add_argument("--dry-run", action="store_true", help="count only, write nothing (the sample is printed)")
    return parser


def _report(result: ExportResult) -> None:
    total = len(result.examples)
    validation = sum(1 for e in result.examples if e["meta"]["validation"])
    print(f"Successful trajectories: {total} ({total - validation} train, {validation} validation); "
          f"duplicates dropped: {result.duplicates}; secrets masked: {result.secrets_masked}; "
          f"personal data masked: {sum(result.pii_masked.values())} {result.pii_masked or ''}".rstrip())
    for reason, count in sorted(result.excluded.items(), key=lambda item: -item[1]):
        print(f"  excluded {reason}: {count}")
    for where, removed in result.leaks_removed.items():
        if any(removed.values()):
            print(f"  near / exact duplicates removed ({where}): {removed}")
    if result.holdout:
        print(f"  frozen evaluation set: {len(result.holdout)} examples held out (written once, never trained on)")


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not args.opt_in:
        print("Nothing exported: this writes your own coding chats (scrubbed of secrets) to a local training file.\n"
              "Run again with --opt-in if you want that (see --help).", file=sys.stderr)
        return 2
    if args.database and args.data_dir:
        database, data_dir = Path(args.database), Path(args.data_dir)
    else:
        from engine.core.settings import get_settings
        paths = get_settings().paths
        database = Path(args.database) if args.database else paths.conversations_file    # her task store
        data_dir = Path(args.data_dir) if args.data_dir else paths.data_dir
    if not database.is_file():
        print(f"Database not found: {database}", file=sys.stderr)
        return 2
    options = ExportOptions(validation_share=args.validation_share, seed=args.seed, max_tool_chars=args.max_tool_chars,
                            keep_paths=args.keep_paths, system=args.system, since=args.since,
                            include_thinking=args.include_thinking, names=tuple(args.name),
                            frozen_dir=args.frozen_dir or str(data_dir / "training" / "frozen_evaluation"),
                            holdout_share=args.holdout_share, bench_dir=args.bench_dir)
    result = collect(database, data_dir, options)
    _report(result)
    out_dir = Path(args.out)
    sample = args.sample if args.sample is not None else (FIRST_SAMPLE if first_export(out_dir) else 0)
    if args.dry_run:
        if sample > 0:
            print(sample_text(result.examples, sample, options.seed))
        return 0
    try:
        manifest = write_export(result, out_dir, options, database, sample)
    except FrozenSetExists as exc:
        print(f"Nothing written: {exc}", file=sys.stderr)
        return 2
    print(f"Written {out_dir / TRAIN}, {out_dir / VALIDATION}, manifest.json, DATASET_CARD.md and your consent in "
          f"{out_dir / CONSENTS}; dataset version {manifest['dataset_version'][:16]}")
    if sample > 0:
        print(f"READ {out_dir / SAMPLE} before the first training: it is what the model would learn from.")
    if len(result.examples) < 50:
        print("NOTE: fewer than 50 examples: a LoRA trained on so little data mostly memorizes; keep collecting "
              "(agent.trace does not matter here: turns are read from the conversation database).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
