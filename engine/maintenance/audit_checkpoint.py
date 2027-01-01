"""
SR26-37: the audit chain's continuity. audit_chain.verify finds a row changed, deleted or forged and a chain line
removed in the middle; what it cannot see from data/ alone is the whole store put back to an OLDER copy (database and
chain together: every line still verifies) or the chain's last lines cut. So the chain's head (line count, last
digest, the last row's id) is kept OUTSIDE data/, beside the secrets key (secret_seal.key_path(): ~/.config/carlegid/
audit_checkpoints/<chain>.json, 0600), sealed with a key derived from that key; every verification and the daily
security job compare the chain with it, then move it forward.

  check(database, write=True)   {"state": ok | failed | unknown, "lines", "since", "problems", "finding",
                                 "unchained", "checkpoint": {lines, written_at} | None, "rows"}
        finding: "" | older_copy (the database no longer holds the row the chain ended with at the checkpoint: the
                 store is an older copy) | cut_tail (the database holds it but the chain is shorter: lines cut) |
                 rewritten (the chain's line at the checkpoint's count has another digest) | checkpoint_altered
                 (the checkpoint file does not open with its key)
        unchained: the rows written before the chain began (never judged, counted apart)
        The checkpoint moves forward only while the chain agrees with it: a finding stays until the owner accepts
        the chain as it is now (accept(): e.g. after restoring a backup on purpose).
  accept(database)              writes the current head as the checkpoint
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import threading
import time
from pathlib import Path
from typing import Any

FOLDER = "audit_checkpoints"
PURPOSE = "audit-checkpoint"
OK, FAILED, UNKNOWN = "ok", "failed", "unknown"
OLDER_COPY, CUT_TAIL, REWRITTEN, ALTERED = "older_copy", "cut_tail", "rewritten", "checkpoint_altered"
_lock = threading.Lock()


def checkpoint_path(database: Any) -> Path:
    from engine.core.platform import secret_seal
    from engine.maintenance import audit_chain

    name = hashlib.sha256(str(audit_chain.chain_path(database)).encode("utf-8")).hexdigest()[:20]
    return secret_seal.key_path().parent / FOLDER / f"{name}.json"


def _mac(body: dict[str, Any]) -> str:
    from engine.core.platform import secret_seal

    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"))
    return hmac.new(secret_seal.derived_key(PURPOSE), canonical.encode("utf-8"), hashlib.sha256).hexdigest()


def read(database: Any) -> tuple[dict[str, Any] | None, bool]:
    """(the checkpoint, intact): (None, True) when there is none yet."""
    try:
        data = json.loads(checkpoint_path(database).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, True
    except (OSError, ValueError):
        return None, False
    if not isinstance(data, dict) or not isinstance(data.get("body"), dict):
        return None, False
    body = data["body"]
    return body, hmac.compare_digest(str(data.get("mac", "")), _mac(body))


def _write(database: Any, count: int, digest: str, row_id: str) -> dict[str, Any]:
    from engine.maintenance import audit_chain

    body = {"chain": str(audit_chain.chain_path(database)), "lines": count, "digest": digest, "row": row_id,
            "written_at": round(time.time(), 3)}
    path = checkpoint_path(database)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    temporary = path.with_name(f".{path.name}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump({"body": body, "mac": _mac(body)}, handle)
    os.replace(temporary, path)
    return body


def _digest_at(database: Any, number: int) -> str | None:
    """The digest of the chain line numbered `number` (None: no such line)."""
    from engine.maintenance import audit_chain

    try:
        with open(audit_chain.chain_path(database), encoding="utf-8") as handle:
            for line in handle:
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if int(entry.get("n", -1)) == number:
                    return str(entry.get("h"))
    except FileNotFoundError:
        return None
    return None


def finding(database: Any, saved: dict[str, Any], count: int) -> str:
    """How the chain now disagrees with the checkpoint ("" = it agrees: the same head, or the head moved forward)."""
    lines = int(saved.get("lines", 0))
    if lines == 0:
        return ""
    if count < lines:
        row = str(saved.get("row", ""))
        held = bool(row) and bool(database.query("SELECT 1 FROM audit_log WHERE id = ?", (row,)))
        return CUT_TAIL if held else OLDER_COPY
    return "" if _digest_at(database, lines) == saved.get("digest") else REWRITTEN


def unchained_rows(database: Any, since: str | None) -> int:
    """Rows written before the chain began (a temporary chat's rows, never chained, are not counted)."""
    temporary = "(conversation_id IS NULL OR conversation_id NOT IN (SELECT id FROM conversations WHERE temporary = 1))"
    if since:
        found = database.query(f"SELECT COUNT(*) AS n FROM audit_log WHERE created_at < ? AND {temporary}", (since,))
    else:
        found = database.query(f"SELECT COUNT(*) AS n FROM audit_log WHERE {temporary}")
    return int(found[0]["n"]) if found else 0


def check(database: Any, write: bool = True) -> dict[str, Any]:
    """The chain verified and compared with its checkpoint, which then moves forward (see the module doc)."""
    from engine.maintenance import audit_chain

    with _lock:
        try:
            count, digest, row_id = audit_chain.head(database)
            report = audit_chain.verify(database)
            saved, intact = read(database)
        except (OSError, RuntimeError, ValueError) as exc:
            return {"state": UNKNOWN, "error": str(exc)[:200] or exc.__class__.__name__, "lines": 0, "since": None, "problems": [],
                    "finding": "", "unchained": 0, "checkpoint": None}
        found = ALTERED if not intact else (finding(database, saved, count) if saved else "")
        if write and not found and count > 0:                 # forward, or the same head with its time renewed
            saved = _write(database, count, digest, row_id)
        state = OK if report["ok"] and not found else FAILED
        return {"state": state, "lines": report["lines"], "since": report["since"], "problems": report["problems"],
                "finding": found, "unchained": unchained_rows(database, report["since"]),
                "checkpoint": {"lines": int(saved.get("lines", 0)), "written_at": saved.get("written_at")}
                if saved else None,
                "checkpoint_lines_now": count}


def not_confirmed() -> str:
    from engine.core.i18n import msg

    return msg("Confirm first: the audit log as it is now becomes its new checkpoint")


def accept(database: Any) -> dict[str, Any]:
    """The chain as it is now becomes the checkpoint (the owner's choice after a finding he understands)."""
    from engine.maintenance import audit_chain

    with _lock:
        count, digest, row_id = audit_chain.head(database)
        return _write(database, count, digest, row_id)


__all__ = ["CUT_TAIL", "OLDER_COPY", "REWRITTEN", "accept", "check", "checkpoint_path", "finding", "not_confirmed",
           "read"]
