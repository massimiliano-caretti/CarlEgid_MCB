"""
FEAT-9: preference pairs for DPO (lora_dpo.py) from the owner's own ratings of CarlEgid's answers. Read-only: the
conversation database is opened READ-ONLY (trajectory_source.open_readonly); nothing in it changes.

Where the ratings are: POST /messages/{id}/feedback (engine/api/routes/chat/chat.py) stores "up" / "down" in
messages.feedback of an assistant message. A regenerated answer keeps the earlier version as hidden rows with
variant_group = the id of the user message it answers and a variant_index (engine/storage/conversation_store).

A pair is built for a user message when one version of its answer is rated "up" and another version is either
  - rated "down"                                   (kind "down"), or
  - not rated, and was replaced by a regeneration before the "up" one was written (kind "regenerated": the owner
    asked for another answer); --only-rated leaves these out.
An answer version is the assistant / tool messages that answer the user message; its text is the last assistant
message with text. A version rated both up and down (two of its messages) is not used.

Owner data only, as the trajectory export (export_trajectories.py): chats of the person at this computer (no
account) or of an admin account; temporary chats, automation / scheduled-task chats and chats marked sensitive
(trajectory_filters.sensitive_chats) are left out. Every text goes through the same scrubber (secrets masked, the
home folder -> "~", personal data masked).

Output (the DPO planner accepts it, lora_dpo.check_data): <out>/train.jsonl and, with --validation-share,
<out>/validation.jsonl (split by chat), one pair per line:
    {"messages": [the last --history messages before the request, the request], "chosen": "...",
     "rejected": "...", "meta": {"kind", "conversation" (hash), "request" (hash)}}
plus consents.jsonl (the owner's OK, as the trajectory export), sample.md (a few pairs, to read before the first
training) and manifest.json (the sha256 of those files and the dataset version). Training waits until the sample is
confirmed as read (I213 F1, trajectory_dataset.sample_unread), as for every export of the owner's chats:
    python scripts/training/train_lora.py --data <out> --sample-read

Usage:
    python scripts/training/pairs_from_feedback.py --opt-in --dry-run
    python scripts/training/pairs_from_feedback.py --opt-in --out data/training/preferences
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import sqlite3
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(PROJECT_DIR), str(Path(__file__).resolve().parent)]
from export_trajectories import Scrubber, is_validation                       # noqa: E402
from trajectory_dataset import (CONSENTS, SAMPLE, SAMPLE_CHARS, TRAIN, VALIDATION, dataset_version,  # noqa: E402
                                file_sha256, owner_only, record_consent)
from trajectory_filters import known_people, sensitive_chats                 # noqa: E402
from trajectory_source import open_readonly, owner_accounts, table_columns   # noqa: E402

DEFAULT_OUT = PROJECT_DIR / "data" / "training" / "preferences"
DEFAULT_HISTORY = 6                       # messages of the conversation kept before the request
DEFAULT_SAMPLE = 20                       # pairs in sample.md
FORMAT, VERSION = "carlegid-preference-pairs", 1
WHAT = ("preference pairs from the owner's own thumbs up / down (and regenerated answers): secrets and personal "
        "data masked; temporary, automation and sensitive chats left out")


@dataclass
class Version:
    first_seq: int
    answer: str
    rating: str | None


@dataclass
class PairsResult:
    pairs: list[dict] = field(default_factory=list)
    excluded: dict[str, int] = field(default_factory=dict)
    duplicates: int = 0
    secrets_masked: int = 0

    def exclude(self, reason: str, count: int = 1) -> None:
        self.excluded[reason] = self.excluded.get(reason, 0) + count


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


# --------------------------------------------------------------------------- #
# Reading: the versions of the answer to one user message
# --------------------------------------------------------------------------- #

def _version(rows: list[sqlite3.Row]) -> Version | None:
    answer = next((row["content"] for row in reversed(rows) if row["role"] == "assistant"
                   and (row["content"] or "").strip()), "")
    if not rows or not answer:
        return None
    ratings = {row["feedback"] for row in rows if row["role"] == "assistant" and row["feedback"] in ("up", "down")}
    return Version(rows[0]["seq"], answer.strip(), ratings.pop() if len(ratings) == 1 else None)


def _until_user(rows: list[sqlite3.Row]) -> list[sqlite3.Row]:
    out = []
    for row in rows:
        if row["role"] == "user":
            break
        out.append(row)
    return out


def _branch_filter(request: sqlite3.Row) -> tuple[str, tuple]:
    """The rows that belong to the request's own line of the conversation: the visible ones, or its kept branch."""
    if not request["hidden"]:
        return "hidden = 0", ()
    return "(hidden = 0 OR (variant_group = ? AND variant_index = ?))", (request["variant_group"],
                                                                          request["variant_index"])


def answer_versions(conn: sqlite3.Connection, request: sqlite3.Row) -> list[Version]:
    """Every version of the answer to a user message: the kept (hidden) ones, then the one shown in its branch."""
    chat = request["conversation_id"]
    kept: dict[int, list[sqlite3.Row]] = {}
    for row in conn.execute("SELECT * FROM messages WHERE conversation_id = ? AND variant_group = ? AND hidden = 1 "
                            "ORDER BY seq", (chat, request["id"])):
        kept.setdefault(int(row["variant_index"] or 0), []).append(row)
    if request["hidden"]:
        shown = conn.execute("SELECT * FROM messages WHERE conversation_id = ? AND variant_group = ? AND "
                             "variant_index = ? AND seq > ? ORDER BY seq",
                             (chat, request["variant_group"], request["variant_index"], request["seq"])).fetchall()
    else:
        shown = conn.execute("SELECT * FROM messages WHERE conversation_id = ? AND hidden = 0 AND seq > ? ORDER BY seq",
                             (chat, request["seq"])).fetchall()
    versions = [_version(_until_user(rows)) for _, rows in sorted(kept.items())] + [_version(_until_user(shown))]
    return sorted((v for v in versions if v is not None), key=lambda v: v.first_seq)


def history(conn: sqlite3.Connection, request: sqlite3.Row, keep: int) -> list[dict]:
    """The last `keep` user / assistant texts before the request in its line of the conversation, then the request."""
    where, params = _branch_filter(request)
    rows = conn.execute(f"SELECT role, content FROM messages WHERE conversation_id = ? AND seq < ? AND {where} "
                        "AND role IN ('user', 'assistant') AND TRIM(content) != '' ORDER BY seq",
                        (request["conversation_id"], request["seq"], *params)).fetchall()
    before = [{"role": row["role"], "content": row["content"]} for row in rows][-keep:] if keep > 0 else []
    while before and before[0]["role"] != "user":       # a prompt starts with the user (chat templates expect it)
        before.pop(0)
    return [*before, {"role": "user", "content": request["content"]}]


def pairs_of(versions: list[Version], only_rated: bool = False) -> list[tuple[Version, Version, str]]:
    """(chosen, rejected, kind) for every "up" version against a "down" or an earlier unrated (regenerated) one."""
    out = []
    for chosen in (v for v in versions if v.rating == "up"):
        for other in versions:
            if other is chosen or other.answer == chosen.answer:
                continue
            if other.rating == "down":
                out.append((chosen, other, "down"))
            elif other.rating is None and not only_rated and other.first_seq < chosen.first_seq:
                out.append((chosen, other, "regenerated"))
    return out


# --------------------------------------------------------------------------- #
# Collection
# --------------------------------------------------------------------------- #

def _blocked_chats(conn: sqlite3.Connection) -> set[str]:
    """Automation / scheduled-task chats: nothing is learned from them (memory_extractor.learning_blocked)."""
    try:
        return {row[0] for row in conn.execute("SELECT conversation_id FROM scheduled_tasks") if row[0]}
    except sqlite3.Error:
        return set()


def collect(database: Path, *, history_messages: int = DEFAULT_HISTORY, only_rated: bool = False,
            validation_share: float = 0.0, seed: int = 0, keep_paths: bool = False, names: tuple[str, ...] = (),
            redact_pii: bool = True) -> PairsResult:
    from engine.security.privacy.pii import PiiRedactor

    result, seen = PairsResult(), set()
    conn = open_readonly(database)
    try:
        owners = owner_accounts(conn)
        sensitive, automation = sensitive_chats(conn), _blocked_chats(conn)
        redactor = PiiRedactor([*known_people(conn), *names]) if redact_pii else None
        scrubber = Scrubber(keep_paths, redactor=redactor)
        temporary = "c.temporary" if "temporary" in table_columns(conn, "conversations") else "0"
        # the user messages whose answer has a rated version: the only ones a pair can come from
        requests = conn.execute(
            f"SELECT m.*, c.user_id AS chat_user_id, {temporary} AS chat_temporary FROM messages m "
            "JOIN conversations c ON c.id = m.conversation_id WHERE m.role = 'user' AND EXISTS ("
            "SELECT 1 FROM messages a WHERE a.conversation_id = m.conversation_id AND a.role = 'assistant' "
            "AND a.feedback = 'up' AND a.seq > m.seq) ORDER BY m.seq").fetchall()
        for request in requests:
            chat = request["conversation_id"]
            if request["chat_user_id"] is not None and request["chat_user_id"] not in owners:
                result.exclude("not_the_owner")
            elif request["chat_temporary"]:
                result.exclude("temporary_chat")
            elif chat in automation:
                result.exclude("automation_chat")
            elif chat in sensitive:
                result.exclude("sensitive_chat")
            elif (request["content"] or "").strip():
                _add_pairs(conn, request, result, seen, scrubber, history_messages, only_rated, validation_share, seed)
        result.secrets_masked = scrubber.hits
    finally:
        conn.close()
    return result


def _add_pairs(conn, request, result: PairsResult, seen: set[str], scrubber: Scrubber, history_messages: int,
               only_rated: bool, validation_share: float, seed: int) -> None:
    found = pairs_of(answer_versions(conn, request), only_rated)
    if not found:
        return                                       # its "up" answer has no other version to be preferred to
    prompt = scrubber.any(history(conn, request, history_messages))
    for chosen, rejected, kind in found:
        pair = {"messages": prompt, "chosen": scrubber.text(chosen.answer), "rejected": scrubber.text(rejected.answer)}
        digest = hashlib.sha256(json.dumps(pair, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
        if digest in seen or pair["chosen"] == pair["rejected"]:
            result.duplicates += 1
            continue
        seen.add(digest)
        pair["meta"] = {"kind": kind, "conversation": _hash(request["conversation_id"]), "request": _hash(request["id"]),
                        "validation": is_validation(request["conversation_id"], validation_share, seed)}
        result.pairs.append(pair)


def sample_text(pairs: list[dict], count: int, seed: int = 0) -> str:
    """Markdown of `count` pairs picked with the seed, as they will be trained on (already scrubbed)."""
    chosen = random.Random(seed).sample(pairs, min(count, len(pairs)))
    lines = [f"# Sample of the preference pairs ({len(chosen)} of {len(pairs)})", "",
             "Read it before the first training: the model learns to prefer each CHOSEN answer to its REJECTED one.",
             ""]
    for number, pair in enumerate(chosen, 1):
        lines += [f"## Pair {number} ({pair['meta']['kind']})", ""]
        for message in pair["messages"]:
            lines += [f"**{message['role']}**: {(message.get('content') or '')[:SAMPLE_CHARS]}", ""]
        lines += [f"**chosen**: {pair['chosen'][:SAMPLE_CHARS]}", "",
                  f"**rejected**: {pair['rejected'][:SAMPLE_CHARS]}", ""]
    return "\n".join(lines)


def write_pairs(result: PairsResult, out_dir: Path, database: Path, sample: int = DEFAULT_SAMPLE,
                seed: int = 0) -> dict[str, int]:
    """
    The pairs, sample.md, manifest.json (what train_lora.py / the engine check before training: no manifest, no
    training) and the consent record.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    files: dict[str, str] = {}
    sides = {TRAIN: [p for p in result.pairs if not p["meta"]["validation"]],
             VALIDATION: [p for p in result.pairs if p["meta"]["validation"]]}
    for name, rows in sides.items():
        path = out_dir / name
        if name == VALIDATION and not rows:
            path.unlink(missing_ok=True)               # a validation file of an earlier export would not match
            continue
        path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
        owner_only(path)
        files[name] = file_sha256(path)
    if sample > 0 and result.pairs:
        (out_dir / SAMPLE).write_text(sample_text(result.pairs, sample, seed), encoding="utf-8")
        owner_only(out_dir / SAMPLE)
        files[SAMPLE] = file_sha256(out_dir / SAMPLE)
    counts = {"train": len(sides[TRAIN]), "validation": len(sides[VALIDATION])}
    created = time.strftime("%Y-%m-%dT%H:%M:%S")
    consent = {"at": created, "what": WHAT, "database": str(database), "counts": counts, "kinds": _kinds(result.pairs)}
    manifest = {"format": FORMAT, "version": VERSION, "created": created, "database": str(database), **counts,
                "kinds": _kinds(result.pairs), "excluded": result.excluded, "duplicates": result.duplicates,
                "secrets_masked": result.secrets_masked, "dataset_version": dataset_version(out_dir), "files": files,
                "consent": consent}
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    owner_only(out_dir / "manifest.json")
    record_consent(out_dir, consent)
    return counts


def _kinds(pairs: list[dict]) -> dict[str, int]:
    kinds: dict[str, int] = {}
    for pair in pairs:
        kinds[pair["meta"]["kind"]] = kinds.get(pair["meta"]["kind"], 0) + 1
    return kinds


# --------------------------------------------------------------------------- #
# Command line
# --------------------------------------------------------------------------- #

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="DPO preference pairs from your own thumbs up / down (opt-in)")
    parser.add_argument("--opt-in", action="store_true", help="required: you agree to export your own chats to a "
                                                              "local file")
    parser.add_argument("--database", help="conversation database (default: from the settings)")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="output folder")
    parser.add_argument("--history", type=int, default=DEFAULT_HISTORY, help="messages kept before the request")
    parser.add_argument("--only-rated", action="store_true", help="pairs only against answers rated down (not the "
                                                                  "regenerated ones)")
    parser.add_argument("--validation-share", type=float, default=0.0, help="share of the chats in validation.jsonl")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--sample", type=int, default=DEFAULT_SAMPLE, help="pairs written to sample.md, to read "
                                                                           "before the first training")
    parser.add_argument("--keep-paths", action="store_true", help="keep the home folder in paths (default: '~')")
    parser.add_argument("--name", action="append", default=[], help="one more name to mask (repeatable)")
    parser.add_argument("--dry-run", action="store_true", help="count only, write nothing")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not args.opt_in:
        print("Nothing exported: this writes your own rated answers (scrubbed of secrets) to a local training file.\n"
              "Run again with --opt-in if you want that (see --help).", file=sys.stderr)
        return 2
    if args.database:
        database = Path(args.database)
    else:
        from engine.core.settings import get_settings
        database = get_settings().paths.conversations_file
    if not database.is_file():
        print(f"Database not found: {database}", file=sys.stderr)
        return 2
    result = collect(database, history_messages=args.history, only_rated=args.only_rated,
                     validation_share=args.validation_share, seed=args.seed, keep_paths=args.keep_paths,
                     names=tuple(args.name))
    print(f"Preference pairs: {len(result.pairs)} {_kinds(result.pairs) or ''}; duplicates dropped: "
          f"{result.duplicates}; secrets masked: {result.secrets_masked}".replace("  ", " "))
    for reason, count in sorted(result.excluded.items(), key=lambda item: -item[1]):
        print(f"  excluded {reason}: {count}")
    if args.dry_run:
        return 0
    out_dir = Path(args.out)
    counts = write_pairs(result, out_dir, database, args.sample, args.seed)
    print(f"Written {out_dir / TRAIN} ({counts['train']} pairs)"
          + (f", {out_dir / VALIDATION} ({counts['validation']})" if counts["validation"] else "")
          + f", manifest.json and your consent in {out_dir / CONSENTS}.")
    if (out_dir / SAMPLE).is_file():
        print(f"Before the first training read {out_dir / SAMPLE}, then: python scripts/training/train_lora.py "
              f"--data {out_dir} --sample-read. Then train with Objective: DPO on this folder.")
    if len(result.pairs) < 50:
        print("NOTE: fewer than 50 pairs: rate more answers (thumbs up / down, or regenerate and rate the better one) "
              "before a DPO run means much.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
