"""
PC-4.4: the accounts' daily quotas (the admin panel's Quotas tab), off by default: integrations.quotas.enabled.

    rows       account_quotas (scope "user" | "group", target_id, messages_per_day, tokens_per_day; main migration step
               36): NULL = no limit of that kind from that row
    the rule   per kind, the account's own row wins; else the highest limit among its groups that set one (the same
               "any of its groups allows it" as the FEAT-19 grants); else integrations.quotas.messages_per_day /
               tokens_per_day (0 = none). An administrator account, and this computer with nobody signed in, is NEVER
               limited; with the switch off nobody is, whatever the rows say
    the day    from this computer's local midnight; messages = the answered turns (turn_stats), tokens = input + output
               tokens of the turns and of the delegated agent runs (agent_run_stats). A turn is counted when it ends,
               so at most server.max_turns_per_user turns may start together just under the limit
    enforced   at the start of a chat turn (ChatRunner.validate: the web, /v1, the channels, recipes, automations; 429
               with Retry-After over the API) and of a delegated agent run (specialist_runner); a refusal is one
               "quota:refused" row of the audit log (at most one per account and kind a minute)

    turn_refusal(services, user_id, entry)  the refusal message (a msg()), None when the account may go on
    status(services, user_id)               limits, today's use and the reset time (the account's own view)
    listing / set_quota / remove            the administrator's rows (the routes check who asks)
"""

from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from engine.core.i18n import Localizable, msg
from engine.core.ids import utc_now_iso
from engine.core.service_views import ConversationStorage

SCOPES = ("user", "group")
KINDS = ("messages_per_day", "tokens_per_day")
MAX_LIMIT = 1_000_000_000
HIT_EVERY_S = 60.0                     # one audit row per account and kind at most this often
MAX_HITS_KEPT = 2048

_lock = threading.Lock()
_version = [0]
_rows: dict[Any, tuple[tuple[int, int], dict[str, Any]]] = {}     # user -> ((versions), its rows)
_hits: dict[tuple[str, str], float] = {}


class QuotaProblem(ValueError):
    """A quota that cannot be set (shown to the administrator)."""


def options(settings: Any) -> dict[str, Any]:
    from engine.core.settings import integration_options

    return integration_options(settings, "quotas")


def enabled(settings: Any) -> bool:
    return options(settings).get("enabled") is True


def _default(settings: Any, kind: str) -> int | None:
    try:
        value = int(options(settings).get(kind) or 0)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def _changed() -> None:
    with _lock:
        _version[0] += 1
        _rows.clear()


def day_start(now: datetime | None = None) -> datetime:
    """This computer's last local midnight (aware)."""
    local = (now or datetime.now()).astimezone()
    return local.replace(hour=0, minute=0, second=0, microsecond=0)


def since_midnight(now: datetime | None = None) -> str:
    """The day's start as the UTC text the stats tables keep (started_at)."""
    return day_start(now).astimezone(timezone.utc).isoformat(timespec="seconds")


def seconds_to_reset(now: datetime | None = None) -> int:
    local = (now or datetime.now()).astimezone()
    return max(1, int((day_start(local) + timedelta(days=1) - local).total_seconds()))


def _table(services: ConversationStorage) -> bool:
    return bool(services.database.query("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'account_quotas'"))


def _admin(services: ConversationStorage, user_id: str) -> bool:
    user = services.users.get(user_id)
    return bool(user) and user.get("role") == "admin"


def _account_rows(services: ConversationStorage, user_id: str) -> dict[str, Any]:
    """The account's own row and its groups' rows (with the group names), cached until a quota, a group or a role
    changes."""
    from engine.security.auth import user_groups

    versions = (_version[0], user_groups.version())
    with _lock:
        cached = _rows.get(user_id)
        if cached is not None and cached[0] == versions:
            return cached[1]
    found: dict[str, Any] = {"admin": _admin(services, user_id), "own": None, "groups": []}
    if not found["admin"] and _table(services):
        own = services.database.query("SELECT messages_per_day, tokens_per_day FROM account_quotas "
                                      "WHERE scope = 'user' AND target_id = ?", (user_id,))
        found["own"] = dict(own[0]) if own else None
        found["groups"] = [dict(row) for row in services.database.query(
            """SELECT g.name, q.messages_per_day, q.tokens_per_day FROM account_quotas q
               JOIN user_groups g ON g.id = q.target_id JOIN user_group_members m ON m.group_id = g.id
               WHERE q.scope = 'group' AND m.user_id = ? ORDER BY g.name COLLATE NOCASE""", (user_id,))]
    with _lock:
        if (_version[0], user_groups.version()) == versions:
            _rows[user_id] = (versions, found)
    return found


def limits(services: ConversationStorage, user_id: str | None,
           ignore_switch: bool = False) -> dict[str, dict[str, Any] | None]:
    """{kind: {"limit", "source": user | group | default, "group"?} or None (no limit)}: the account's effective
    limits now (all None: switch off, the owner, nothing set). ignore_switch: what would apply with the switch on
    (the admin panel's preview)."""
    if user_id is None or not (ignore_switch or enabled(services.settings)):
        return {kind: None for kind in KINDS}
    rows = _account_rows(services, user_id)
    if rows["admin"]:
        return {kind: None for kind in KINDS}
    found: dict[str, dict[str, Any] | None] = {}
    for kind in KINDS:
        own = (rows["own"] or {}).get(kind)
        if own is not None:
            found[kind] = {"limit": int(own), "source": "user"}
            continue
        groups = [row for row in rows["groups"] if row.get(kind) is not None]
        if groups:
            best = max(groups, key=lambda row: int(row[kind]))
            found[kind] = {"limit": int(best[kind]), "source": "group", "group": best["name"]}
            continue
        default = _default(services.settings, kind)
        found[kind] = {"limit": default, "source": "default"} if default is not None else None
    return found


def used_today(services: ConversationStorage, user_ids: list[str] | None = None) -> dict[str, dict[str, int]]:
    """{account: {"messages", "tokens"}} since this computer's midnight: of the given accounts, or of every account
    that used CarlEgid today. One aggregate query per table, on the (started_at, user_id) indexes."""
    since = since_midnight()
    who, params = "", [since]
    if user_ids is not None:
        if not user_ids:
            return {}
        who = f" AND user_id IN ({','.join('?' * len(user_ids))})"
        params += list(user_ids)
    found: dict[str, dict[str, int]] = {}
    for row in services.database.query(
            f"""SELECT user_id, COUNT(*) AS messages, COALESCE(SUM(prompt_tokens + output_tokens), 0) AS tokens
                FROM turn_stats WHERE started_at >= ? AND user_id IS NOT NULL{who} GROUP BY user_id""", tuple(params)):
        found[row["user_id"]] = {"messages": int(row["messages"]), "tokens": int(row["tokens"])}
    if services.database.query("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'agent_run_stats'"):
        for row in services.database.query(
                f"""SELECT user_id, COALESCE(SUM(prompt_tokens + output_tokens), 0) AS tokens FROM agent_run_stats
                    WHERE started_at >= ? AND user_id IS NOT NULL{who} GROUP BY user_id""", tuple(params)):
            entry = found.setdefault(row["user_id"], {"messages": 0, "tokens": 0})
            entry["tokens"] += int(row["tokens"])
    return found


def status(services: ConversationStorage, user_id: str | None) -> dict[str, Any]:
    """The account's own view: the switch, its limits, today's use and the seconds to the reset."""
    found = limits(services, user_id)
    used = used_today(services, [user_id]).get(user_id, {"messages": 0, "tokens": 0}) if user_id else \
        {"messages": 0, "tokens": 0}
    return {"enabled": enabled(services.settings), "limited": any(found.values()),
            "limits": found, "used": used, "resets_in_s": seconds_to_reset()}


def _record_hit(services: ConversationStorage, user_id: str, kind: str, limit: int, used: int, entry: str) -> None:
    now = time.monotonic()
    with _lock:
        if now - _hits.get((user_id, kind), -HIT_EVERY_S) < HIT_EVERY_S:
            return
        if len(_hits) > MAX_HITS_KEPT:
            _hits.clear()
        _hits[(user_id, kind)] = now
    from engine.maintenance.audit_log import OUTCOME_DENIED, AuditLog

    AuditLog(services.database).record("quota:refused", {"kind": kind, "limit": limit, "used": used, "entry": entry},
                                       OUTCOME_DENIED, f"{kind} {used}/{limit} ({entry})", None, user_id,
                                       agent="quotas")


def turn_refusal(services: ConversationStorage, user_id: str | None, entry: str = "chat") -> Localizable | None:
    """Why this account may not start a turn (entry "chat") or an agent run ("agent") now; None = it may. Costs
    nothing with the switch off or for the owner; else one small query per table."""
    if user_id is None or not enabled(services.settings):
        return None
    found = limits(services, user_id)
    if not any(found.values()):
        return None
    used = used_today(services, [user_id]).get(user_id, {"messages": 0, "tokens": 0})
    hours = max(1, round(seconds_to_reset() / 3600))
    messages, tokens = found["messages_per_day"], found["tokens_per_day"]
    if messages and used["messages"] >= messages["limit"]:
        _record_hit(services, user_id, "messages_per_day", messages["limit"], used["messages"], entry)
        return msg("You have used today's {limit} messages: the quota starts again in about {hours} h. Ask the "
                   "administrator if you need more", limit=messages["limit"], hours=hours)
    if tokens and used["tokens"] >= tokens["limit"]:
        _record_hit(services, user_id, "tokens_per_day", tokens["limit"], used["tokens"], entry)
        return msg("You have used today's {limit} tokens: the quota starts again in about {hours} h. Ask the "
                   "administrator if you need more", limit=tokens["limit"], hours=hours)
    return None


# ------------------------------------------------------------------------------------------- the administrator's rows

def listing(services: ConversationStorage) -> list[dict[str, Any]]:
    if not _table(services):
        return []
    return [dict(row) for row in services.database.query(
        "SELECT scope, target_id, messages_per_day, tokens_per_day, updated_at FROM account_quotas "
        "ORDER BY scope, target_id")]


def _value(raw: Any) -> int | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or int(raw) != raw or not 0 <= raw <= MAX_LIMIT:
        raise QuotaProblem(msg("A limit is a whole number from 0 to {max}, or empty for no limit", max=MAX_LIMIT))
    return int(raw)


def set_quota(services: ConversationStorage, scope: str, target_id: str, messages_per_day: Any = None,
              tokens_per_day: Any = None) -> dict[str, Any] | None:
    """The row of an account or a group (both limits empty: the row removed, None returned). QuotaProblem: an unknown
    scope or a wrong value; LookupError: no such account or group."""
    if scope not in SCOPES:
        raise QuotaProblem(msg("A quota is for an account or a group"))
    values = (_value(messages_per_day), _value(tokens_per_day))
    if scope == "user":
        user = services.users.get(target_id)
        if user is None:
            raise LookupError(target_id)
        if user.get("role") == "admin" and any(value is not None for value in values):
            raise QuotaProblem(msg("An administrator is never limited"))
    elif not services.database.query("SELECT 1 FROM user_groups WHERE id = ?", (target_id,)):
        raise LookupError(target_id)
    if all(value is None for value in values):
        remove(services, scope, target_id)
        return None
    with services.database.transaction() as conn:
        conn.execute("INSERT OR REPLACE INTO account_quotas (scope, target_id, messages_per_day, tokens_per_day, "
                     "updated_at) VALUES (?, ?, ?, ?, ?)", (scope, target_id, *values, utc_now_iso()))
    _changed()
    return next(row for row in listing(services) if row["scope"] == scope and row["target_id"] == target_id)


def remove(services: ConversationStorage, scope: str, target_id: str) -> bool:
    if not _table(services):
        return False
    with services.database.transaction() as conn:
        gone = conn.execute("DELETE FROM account_quotas WHERE scope = ? AND target_id = ?", (scope, target_id)).rowcount
    _changed()
    return bool(gone)


def forget(conn: Any, scope: str, target_id: str) -> None:
    """Inside the caller's transaction: an account or a group deleted takes its row with it."""
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'account_quotas'").fetchone():
        conn.execute("DELETE FROM account_quotas WHERE scope = ? AND target_id = ?", (scope, target_id))
    _changed()


__all__ = ["KINDS", "MAX_LIMIT", "QuotaProblem", "SCOPES", "day_start", "enabled", "forget", "limits", "listing",
           "options", "remove", "seconds_to_reset", "set_quota", "since_midnight", "status", "turn_refusal",
           "used_today"]
