"""
Invite codes for new accounts (UNS-22): the owner hands a code to a person, the person creates an account from the
network with it.

  - A code is 16 characters of an alphabet without look-alikes (no 0/O, 1/I/L), shown as XXXX-XXXX-XXXX-XXXX:
    about 79 random bits. It is shown ONCE, when it is made: only its sha256 is stored, with its first group (the
    hint) so the owner recognises it in his list.
  - Single use or N uses, an expiry always (at most MAX_HOURS), an optional note, revocable at any time; a revoked or
    used-up code stays in the list (nothing is deleted).
  - A code carries NO role: the table has no role column and every account made with one is an ordinary user
    (engine/api/routes/system/auth.py registers it with ROLE_USER, whatever the request says and wherever it comes
    from). Only the owner is ever admin.
  - Checking a code compares its hash with every usable code in constant time (hmac.compare_digest, no early exit):
    the time does not tell how much of a guess was right. The usable codes are few (MAX_ACTIVE), so the scan is cheap.
    The attempts are rate limited per network address by the registration route.
  - A use is reserved atomically before the account is made (a code with one use left cannot make two accounts at
    once) and given back when the account could not be made (a name already taken).
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from engine.core.i18n import msg
from engine.core.ids import new_id, utc_now_iso
from engine.storage.database import Database

ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
CODE_CHARS = 16
GROUP = 4
MAX_USES = 100
MAX_HOURS = 24 * 90                    # a code lives at most 90 days
DEFAULT_HOURS = 24 * 7
MAX_ACTIVE = 50                        # usable codes at once (bounds the constant-time scan)
MAX_NOTE_CHARS = 120
LISTED = 200                           # codes shown in the owner's list, newest first
_SEPARATORS = re.compile(r"[\s\-_.]+")


class InviteError(ValueError):
    """An invalid request of the owner (the text, made with msg(), is shown to him)."""


def normalize(code: str | None) -> str:
    """The code as typed (any case, spaces or hyphens between the groups) in its stored form."""
    return _SEPARATORS.sub("", code or "").upper()[:64]


def code_hash(code: str) -> str:
    return hashlib.sha256(normalize(code).encode("utf-8", "surrogateescape")).hexdigest()


def new_code() -> str:
    raw = "".join(secrets.choice(ALPHABET) for _ in range(CODE_CHARS))
    return "-".join(raw[i:i + GROUP] for i in range(0, CODE_CHARS, GROUP))


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


def _state(row, now: str) -> str:
    if row["revoked_at"]:
        return "revoked"
    if row["uses"] >= row["max_uses"]:
        return "used"
    return "expired" if row["expires_at"] <= now else "active"


class InviteStore:
    """The invite codes of the main database (tables invite_codes / invite_uses, main migration step 26)."""

    def __init__(self, database: Database):
        self._db = database

    # ------------------------------------------------------------------ the owner's side

    def create(self, created_by: str | None, max_uses: int = 1, expires_in_hours: float = DEFAULT_HOURS,
               note: str = "") -> tuple[dict[str, Any], str]:
        """A new code: (its record, the plain code). The plain code is returned only here."""
        if not 1 <= int(max_uses) <= MAX_USES:
            raise InviteError(msg("An invite code can be used from 1 to {limit} times", limit=MAX_USES))
        if not 0 < float(expires_in_hours) <= MAX_HOURS:
            raise InviteError(msg("An invite code lasts at most {days} days", days=MAX_HOURS // 24))
        if self.active_count() >= MAX_ACTIVE:
            raise InviteError(msg("At most {limit} usable invite codes at once: revoke one first", limit=MAX_ACTIVE))
        code, invite_id = new_code(), new_id()
        expires = _iso(datetime.now(timezone.utc) + timedelta(hours=float(expires_in_hours)))
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO invite_codes (id, code_hash, hint, note, max_uses, uses, expires_at, created_by, "
                         "created_at) VALUES (?, ?, ?, ?, ?, 0, ?, ?, ?)",
                         (invite_id, code_hash(code), code[:GROUP], (note or "").strip()[:MAX_NOTE_CHARS],
                          int(max_uses), expires, created_by, utc_now_iso()))
        return self.get(invite_id), code

    def get(self, invite_id: str) -> dict[str, Any] | None:
        rows = self._db.query("SELECT * FROM invite_codes WHERE id = ?", (invite_id,))
        return self._public(rows[0], utc_now_iso()) if rows else None

    def list(self) -> list[dict[str, Any]]:
        now = utc_now_iso()
        rows = self._db.query("SELECT * FROM invite_codes ORDER BY created_at DESC, id LIMIT ?", (LISTED,))
        uses: dict[str, list[dict[str, Any]]] = {}
        if rows:
            marks = ",".join("?" * len(rows))
            for use in self._db.query(
                    f"SELECT u.invite_id, u.user_id, u.used_at, a.username FROM invite_uses u LEFT JOIN users a "
                    f"ON a.id = u.user_id WHERE u.invite_id IN ({marks}) ORDER BY u.used_at", tuple(r["id"] for r in rows)):
                uses.setdefault(use["invite_id"], []).append(
                    {"user_id": use["user_id"], "username": use["username"], "used_at": use["used_at"]})
        return [{**self._public(row, now), "joined": uses.get(row["id"], [])} for row in rows]

    def revoke(self, invite_id: str) -> dict[str, Any] | None:
        """The code stops working at once; it stays in the list (revoked). None when there is no such code."""
        with self._db.transaction() as conn:
            conn.execute("UPDATE invite_codes SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
                         (utc_now_iso(), invite_id))
        return self.get(invite_id)

    def active_count(self) -> int:
        return self._db.query("SELECT COUNT(*) AS n FROM invite_codes WHERE revoked_at IS NULL AND uses < max_uses "
                              "AND expires_at > ?", (utc_now_iso(),))[0]["n"]

    # ------------------------------------------------------------------ the registration's side

    def reserve(self, code: str | None) -> dict[str, Any] | None:
        """Takes one use of a usable code (atomically); None when the code is wrong, used up, expired or revoked."""
        digest = code_hash(code or "")
        now = utc_now_iso()
        found = None
        for row in self._db.query("SELECT id, code_hash FROM invite_codes WHERE revoked_at IS NULL AND uses < max_uses "
                                  "AND expires_at > ?", (now,)):
            if hmac.compare_digest(row["code_hash"], digest):          # every row compared: no early exit
                found = row["id"]
        if found is None:
            return None
        with self._db.transaction() as conn:
            taken = conn.execute("UPDATE invite_codes SET uses = uses + 1 WHERE id = ? AND revoked_at IS NULL AND "
                                 "uses < max_uses AND expires_at > ?", (found, now)).rowcount
        return self.get(found) if taken == 1 else None

    def release(self, invite_id: str) -> None:
        """Gives back a reserved use (the account could not be made)."""
        with self._db.transaction() as conn:
            conn.execute("UPDATE invite_codes SET uses = uses - 1 WHERE id = ? AND uses > 0", (invite_id,))

    def record_use(self, invite_id: str, user_id: str) -> None:
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO invite_uses (invite_id, user_id, used_at) VALUES (?, ?, ?)",
                         (invite_id, user_id, utc_now_iso()))

    # ------------------------------------------------------------------

    @staticmethod
    def _public(row, now: str) -> dict[str, Any]:
        """A code as the owner's list shows it: never its hash."""
        return {"id": row["id"], "hint": f"{row['hint']}-…", "note": row["note"], "max_uses": row["max_uses"],
                "uses": row["uses"], "expires_at": row["expires_at"], "created_at": row["created_at"],
                "revoked_at": row["revoked_at"], "created_by": row["created_by"], "state": _state(row, now)}
