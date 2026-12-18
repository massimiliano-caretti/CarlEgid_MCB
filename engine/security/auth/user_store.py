"""
Optional user accounts and sign-in sessions.

Without accounts CarlEgid works as a "guest" (user_id = None): everything stays
as before. Whoever creates an account (user name + password) gets:
  - their own chats, visible only after signing in
  - their own long-term memory (CarlEgid remembers who they are and what they said)
  - their own permanent instructions

Sessions use a random token handed to the browser; the database stores only
its SHA-256 hash, so a copy of the database does not allow anyone to be
impersonated.
"""

from __future__ import annotations

import functools
import hashlib
import re
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any

from engine.security.auth.access_policy import ROLE_ADMIN, ROLE_USER, ROLES
from engine.security.auth import totp
from engine.security.auth.password_hashing import hash_password, needs_upgrade, verify_password
from engine.core.i18n import msg
from engine.core.ids import new_id, utc_now_iso
from engine.storage.database import Database

USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_.\-]{3,32}$")
SESSION_LIFETIME = timedelta(days=14)        # SEC-5: a session unused this long ends (was 60 days)
SESSION_MAX_AGE = timedelta(days=30)         # SEC-5: and every session ends this long after its sign-in
LAST_SEEN_UPDATE_INTERVAL = timedelta(minutes=10)
STEP_UP_WINDOW = timedelta(minutes=10)       # SR26-06: how recent a sign-in (or a password again) sensitive admin needs
SESSION_ID_CHARS = 16          # prefix of the token hash used as public session id


class AuthError(ValueError):
    """Invalid credentials or registration data (the text, created with msg(), is shown to the user)."""


class TotpRequired(AuthError):
    """Password accepted, but the account has two-step sign-in: the authenticator code is needed."""


@functools.lru_cache(maxsize=2)
def _dummy_password_hash(upgrade: bool = False) -> str:
    """Verified when the user name does not exist (the same work as a real check); no password matches it."""
    return hash_password(secrets.token_urlsafe(16), upgrade)


def _new_password(password: str | None, username: str = "", display_name: str = "",
                  second_factor: bool = False) -> None:
    """SR26-02: the one policy (password_policy.py), checked whenever a password is set, never at sign-in."""
    from engine.security.auth.password_policy import problem

    refused = problem(password, username=username, display_name=display_name or "", second_factor=second_factor)
    if refused:
        raise AuthError(refused)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


GENDERS = ("masculine", "feminine", "neutral")      # the user's own (the owner, 2026-11-06): his circle's colour


def _gender(value: str | None) -> str:
    """A valid gender ("" = not chosen: accounts of before); anything else refused."""
    gender = (value or "").strip().lower()
    if gender and gender not in GENDERS:
        raise AuthError(msg("Choose masculine, feminine or neutral"))
    return gender


def _user_to_dict(row) -> dict[str, Any]:
    keys = row.keys() if hasattr(row, "keys") else ()
    return {"id": row["id"], "username": row["username"], "display_name": row["display_name"],
            "role": row["role"] or ROLE_USER, "totp_enabled": bool(row["totp_enabled"]), "created_at": row["created_at"],
            "gender": (row["gender"] if "gender" in keys else "") or "",
            "disabled": bool(row["disabled"]) if "disabled" in keys else False}      # FEAT-20: SCIM deactivated


class UserStore:
    def __init__(self, database: Database, settings: Any = None):
        self._db = database
        self._settings = settings                        # auth.password_hash_upgrade (SR26-03), read at each use
        self._last_totp_counter: dict[str, int] = {}     # user id -> time step of the last code used to sign in

    def _upgrade(self) -> bool:
        return bool(getattr(getattr(self._settings, "auth", None), "password_hash_upgrade", False))

    # ------------------------------------------------------------------ #
    # Account
    # ------------------------------------------------------------------ #

    def register(self, username: str, password: str, display_name: str | None = None, role: str = ROLE_USER,
                 gender: str | None = None) -> dict[str, Any]:
        username = (username or "").strip()
        gender = _gender(gender)
        if not USERNAME_PATTERN.match(username):
            raise AuthError(msg("Invalid user name: 3-32 characters among letters, digits, dot, hyphen and underscore"))
        _new_password(password, username, display_name or "")
        if self._db.query("SELECT 1 FROM users WHERE username = ?", (username,)):
            raise AuthError(msg("User name already in use"))
        user_id = new_id()
        stored = hash_password(password, self._upgrade())       # before the transaction: never under the lock
        try:
            with self._db.transaction() as conn:
                conn.execute(
                    "INSERT INTO users (id, username, display_name, password_hash, role, created_at, gender) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (user_id, username, (display_name or username).strip()[:60], stored,
                     role if role in ROLES else ROLE_USER, utc_now_iso(), gender),
                )
        except sqlite3.IntegrityError as exc:      # the same name registered at the same moment (UNIQUE NOCASE)
            raise AuthError(msg("User name already in use")) from exc
        return self.get(user_id)

    def authenticate(self, username: str, password: str, code: str | None = None) -> dict[str, Any]:
        rows = self._db.query("SELECT * FROM users WHERE username = ?", ((username or "").strip(),))
        # An unknown user name costs the same scrypt derivation as a known one: the answer time does not reveal
        # which accounts exist
        stored = rows[0]["password_hash"] if rows else _dummy_password_hash(self._upgrade())
        if not verify_password(password or "", stored) or not rows:
            raise AuthError(msg("Wrong user name or password"))
        if "disabled" in rows[0].keys() and rows[0]["disabled"]:        # FEAT-20: deactivated by the provider
            raise AuthError(msg("This account is disabled: ask the owner"))
        self._check_code(rows[0], code)
        if self._upgrade() and needs_upgrade(stored):
            self._rehash(rows[0]["id"], password, stored)
        return _user_to_dict(rows[0])

    def _rehash(self, user_id: str, password: str, stored: str) -> None:
        """SR26-03, switch on: the password just proven is stored again with OWASP's parameters. Only if the hash is
        still the one checked (a password changed meanwhile wins); a hash is never rewritten to a weaker one."""
        upgraded = hash_password(password, upgrade=True)
        with self._db.transaction() as conn:
            conn.execute("UPDATE users SET password_hash = ? WHERE id = ? AND password_hash = ?",
                         (upgraded, user_id, stored))

    def _check_code(self, row, code: str | None) -> None:
        if row["totp_enabled"]:
            if not code:
                raise TotpRequired(msg("Enter the code from your authenticator app"))
            counter = totp.matching_counter(row["totp_secret"], code)
            # A code works once: the same (or an older) code cannot sign in again within its validity window
            if counter is None or counter <= self._last_totp_counter.get(row["id"], -1):
                raise AuthError(msg("Wrong authenticator code"))
            self._last_totp_counter[row["id"]] = counter

    def second_step(self, user_id: str, code: str | None) -> None:
        """FEAT-20: the account's own two-step code after a sign-in the directory vouched for (LDAP)."""
        rows = self._db.query("SELECT * FROM users WHERE id = ?", (user_id,))
        if not rows:
            raise AuthError(msg("Wrong user name or password"))
        self._check_code(rows[0], code)

    # ------------------------------------------------------------------ #
    # Two-step sign-in (TOTP)
    # ------------------------------------------------------------------ #

    def begin_totp_setup(self, user_id: str) -> str:
        """
        Creates a new secret (not active until the first code is confirmed) and returns it. Refused while two-step
        sign-in is active: a stolen session must not be able to turn it off without the password (/totp/disable).
        """
        secret = totp.new_secret()
        with self._db.transaction() as conn:
            changed = conn.execute("UPDATE users SET totp_secret = ? WHERE id = ? AND totp_enabled = 0",
                                   (secret, user_id)).rowcount
        if not changed:
            raise AuthError(msg("Two-step sign-in is already active: turn it off first"))
        return secret

    def confirm_totp(self, user_id: str, code: str) -> bool:
        """Activates two-step sign-in when the code proves the authenticator app was set up correctly."""
        rows = self._db.query("SELECT totp_secret FROM users WHERE id = ?", (user_id,))
        if not rows or not totp.verify(rows[0]["totp_secret"] or "", code):
            return False
        with self._db.transaction() as conn:
            conn.execute("UPDATE users SET totp_enabled = 1 WHERE id = ?", (user_id,))
        return True

    def disable_totp(self, user_id: str) -> None:
        with self._db.transaction() as conn:
            conn.execute("UPDATE users SET totp_secret = NULL, totp_enabled = 0 WHERE id = ?", (user_id,))

    def check_new_password(self, user_id: str, password: str | None, display_name: str | None = None) -> None:
        """The policy for this account: its names, and 8 characters instead of 15 when two-step sign-in is active."""
        rows = self._db.query("SELECT username, display_name, totp_enabled FROM users WHERE id = ?", (user_id,))
        row = rows[0] if rows else {"username": "", "display_name": "", "totp_enabled": 0}
        _new_password(password, row["username"] or "", display_name or row["display_name"] or "",
                      bool(row["totp_enabled"]))

    def find_by_username(self, username: str) -> dict[str, Any] | None:
        rows = self._db.query("SELECT * FROM users WHERE username = ?", ((username or "").strip().lstrip("@"),))
        return _user_to_dict(rows[0]) if rows else None

    def get(self, user_id: str) -> dict[str, Any] | None:
        rows = self._db.query("SELECT * FROM users WHERE id = ?", (user_id,))
        return _user_to_dict(rows[0]) if rows else None

    def update_profile(self, user_id: str, display_name: str | None = None, new_password: str | None = None,
                       gender: str | None = None) -> dict[str, Any]:
        if new_password is not None:
            self.check_new_password(user_id, new_password, display_name)
        stored = hash_password(new_password, self._upgrade()) if new_password else None
        with self._db.transaction() as conn:
            if display_name:
                conn.execute("UPDATE users SET display_name = ? WHERE id = ?", (display_name.strip()[:60], user_id))
            if new_password:
                conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (stored, user_id))
            if gender:
                conn.execute("UPDATE users SET gender = ? WHERE id = ?", (_gender(gender), user_id))
        return self.get(user_id)

    # ------------------------------------------------------------------ #
    # User management (owner only)
    # ------------------------------------------------------------------ #

    def list_users(self) -> list[dict[str, Any]]:
        rows = self._db.query(
            "SELECT u.*, (SELECT MAX(last_seen) FROM sessions s WHERE s.user_id = u.id) AS last_seen "
            "FROM users u ORDER BY u.created_at")
        return [{**_user_to_dict(row), "last_seen": row["last_seen"]} for row in rows]

    def admin_count(self) -> int:
        return self._db.query("SELECT COUNT(*) AS n FROM users WHERE role = ?", (ROLE_ADMIN,))[0]["n"]

    def set_role(self, user_id: str, role: str) -> dict[str, Any]:
        if role not in ROLES:
            raise AuthError(msg("Invalid role: {role}", role=role))
        with self._db.transaction() as conn:
            conn.execute("UPDATE users SET role = ? WHERE id = ?", (role, user_id))
        from engine.security.auth.user_groups import account_changed
        account_changed()                                # FEAT-19: the owner flag cached by the groups
        return self.get(user_id)

    def reset_password(self, user_id: str, new_password: str) -> None:
        """New password set by the owner: the open sessions are closed."""
        self.check_new_password(user_id, new_password)
        stored = hash_password(new_password, self._upgrade())
        with self._db.transaction() as conn:
            conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (stored, user_id))
            conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))

    def delete(self, user_id: str) -> bool:
        """Deletes the account (and its sessions). The data is deleted with account_cleanup."""
        with self._db.transaction() as conn:
            return conn.execute("DELETE FROM users WHERE id = ?", (user_id,)).rowcount > 0

    # ------------------------------------------------------------------ #
    # Personal permanent instructions
    # ------------------------------------------------------------------ #

    def get_instructions(self, user_id: str) -> str:
        rows = self._db.query("SELECT instructions FROM users WHERE id = ?", (user_id,))
        return (rows[0]["instructions"] or "") if rows else ""

    def set_instructions(self, user_id: str, text: str) -> str:
        with self._db.transaction() as conn:
            conn.execute("UPDATE users SET instructions = ? WHERE id = ?", (text, user_id))
        return text

    # ------------------------------------------------------------------ #
    # Sessions
    # ------------------------------------------------------------------ #

    def create_session(self, user_id: str, user_agent: str = "", address: str = "") -> str:
        """Creates a session and returns the token to hand to the browser."""
        token = secrets.token_urlsafe(32)
        now = utc_now_iso()
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO sessions (token_hash, user_id, created_at, last_seen, user_agent, address) VALUES (?, ?, ?, ?, ?, ?)",
                         (_token_hash(token), user_id, now, now, user_agent[:300], address[:64]))
        return token

    def list_sessions(self, user_id: str, current_token: str | None = None) -> list[dict[str, Any]]:
        """Devices signed in to the account, most recently used first. The id is a prefix of the token hash."""
        current = _token_hash(current_token) if current_token else ""
        rows = self._db.query("SELECT * FROM sessions WHERE user_id = ? ORDER BY last_seen DESC", (user_id,))
        return [{"id": row["token_hash"][:SESSION_ID_CHARS], "created_at": row["created_at"], "last_seen": row["last_seen"],
                 "user_agent": row["user_agent"] or "", "address": row["address"] or "", "current": row["token_hash"] == current}
                for row in rows]

    def revoke_session(self, user_id: str, session_id: str) -> bool:
        if len(session_id) != SESSION_ID_CHARS or not session_id.isalnum():
            return False
        with self._db.transaction() as conn:
            return conn.execute("DELETE FROM sessions WHERE user_id = ? AND token_hash LIKE ?", (user_id, f"{session_id}%")).rowcount > 0

    def revoke_other_sessions(self, user_id: str, current_token: str) -> int:
        with self._db.transaction() as conn:
            return conn.execute("DELETE FROM sessions WHERE user_id = ? AND token_hash != ?", (user_id, _token_hash(current_token))).rowcount

    def user_for_token(self, token: str | None) -> dict[str, Any] | None:
        if not token:
            return None
        rows = self._db.query(
            "SELECT u.*, s.last_seen, s.created_at AS signed_in FROM sessions s JOIN users u ON u.id = s.user_id "
            "WHERE s.token_hash = ?",
            (_token_hash(token),),
        )
        if not rows or ("disabled" in rows[0].keys() and rows[0]["disabled"]):   # FEAT-20: a disabled account
            return None
        last_seen = datetime.fromisoformat(rows[0]["last_seen"])
        signed_in = datetime.fromisoformat(rows[0]["signed_in"])
        now = datetime.now(timezone.utc)
        if now - last_seen > SESSION_LIFETIME or now - signed_in > SESSION_MAX_AGE:
            self.delete_session(token)
            return None
        if datetime.now(timezone.utc) - last_seen > LAST_SEEN_UPDATE_INTERVAL:
            with self._db.transaction() as conn:
                conn.execute("UPDATE sessions SET last_seen = ? WHERE token_hash = ?", (utc_now_iso(), _token_hash(token)))
        return _user_to_dict(rows[0])

    def recently_verified(self, token: str | None, now: datetime | None = None) -> bool:
        """SR26-06: the session exists and its sign-in, or its last password check (mark_verified), is within
        STEP_UP_WINDOW. A session written by a release without verified_at counts from its sign-in."""
        if not token:
            return False
        rows = self._db.query("SELECT COALESCE(verified_at, created_at) AS verified FROM sessions WHERE token_hash = ?",
                              (_token_hash(token),))
        if not rows or not rows[0]["verified"]:
            return False
        try:
            age = (now or datetime.now(timezone.utc)) - datetime.fromisoformat(rows[0]["verified"])
        except (TypeError, ValueError):                  # a damaged or naive time: not recent
            return False
        return timedelta(0) <= age <= STEP_UP_WINDOW

    def mark_verified(self, token: str) -> str | None:
        """The password was entered again in this session: sensitive administration is allowed for STEP_UP_WINDOW.
        Returns the moment it stops (ISO), None when the session no longer exists."""
        now = datetime.now(timezone.utc)
        with self._db.transaction() as conn:
            changed = conn.execute("UPDATE sessions SET verified_at = ? WHERE token_hash = ?",
                                   (now.isoformat(), _token_hash(token))).rowcount
        return (now + STEP_UP_WINDOW).isoformat() if changed else None

    def delete_session(self, token: str) -> None:
        with self._db.transaction() as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(token),))
