"""
Per-viewer key-value storage of an artifact (the `storage` capability, table artifact_kv).

Each viewer has his own values: a remembered tab, a filter, a draft. They are kept on the server, per account and
artifact, so they follow the viewer to his other devices; no viewer ever reads another's. A value is any JSON value,
stored as its JSON text. Limits (named below) are checked inside the write's transaction, so two writes at once can
never pass them together.
"""

from __future__ import annotations

import json
import re
from typing import Any

from engine.assistant.artifacts.runtime.access import RuntimeRefused
from engine.core.i18n import msg
from engine.core.ids import utc_now_iso
from engine.storage.database import Database

MAX_KEY_CHARS = 200
MAX_VALUE_BYTES = 64 * 1024                 # one value
MAX_KEYS_PER_VIEWER = 500                   # per viewer and artifact
MAX_BYTES_PER_VIEWER = 1024 * 1024          # all of a viewer's values in one artifact
KEY = re.compile(r"^[^\x00-\x1f]{1,%d}$" % MAX_KEY_CHARS)


def _key(key: str) -> str:
    if not isinstance(key, str) or not KEY.match(key):
        raise RuntimeRefused(400, msg("A storage key is 1-{limit} printable characters", limit=MAX_KEY_CHARS))
    return key


def _encoded(value: Any) -> str:
    try:
        text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError) as exc:
        raise RuntimeRefused(400, msg("The value is not JSON")) from exc
    if len(text.encode("utf-8")) > MAX_VALUE_BYTES:
        raise RuntimeRefused(413, msg("The value is larger than {limit} KB", limit=MAX_VALUE_BYTES // 1024))
    return text


class ViewerStorage:
    def __init__(self, database: Database):
        self._db = database

    def get(self, artifact_id: str, viewer_key: str, key: str) -> dict[str, Any]:
        rows = self._db.query("SELECT value, updated_at FROM artifact_kv WHERE artifact_id = ? AND viewer = ? AND key = ?",
                              (artifact_id, viewer_key, _key(key)))
        if not rows:
            return {"key": key, "found": False, "value": None}
        return {"key": key, "found": True, "value": json.loads(rows[0]["value"]), "updated_at": rows[0]["updated_at"]}

    def keys(self, artifact_id: str, viewer_key: str) -> list[str]:
        rows = self._db.query("SELECT key FROM artifact_kv WHERE artifact_id = ? AND viewer = ? ORDER BY key",
                              (artifact_id, viewer_key))
        return [row["key"] for row in rows]

    def set(self, artifact_id: str, viewer_key: str, key: str, value: Any) -> dict[str, Any]:
        key, text = _key(key), _encoded(value)
        size, now = len(text.encode("utf-8")), utc_now_iso()
        with self._db.transaction() as connection:
            used = connection.execute(
                "SELECT COUNT(*), COALESCE(SUM(size), 0) FROM artifact_kv WHERE artifact_id = ? AND viewer = ? "
                "AND key != ?", (artifact_id, viewer_key, key)).fetchone()
            if used[0] >= MAX_KEYS_PER_VIEWER:
                raise RuntimeRefused(413, msg("This artifact keeps at most {limit} values per viewer",
                                              limit=MAX_KEYS_PER_VIEWER))
            if used[1] + size > MAX_BYTES_PER_VIEWER:
                raise RuntimeRefused(413, msg("This artifact keeps at most {limit} MB per viewer",
                                              limit=MAX_BYTES_PER_VIEWER // (1024 * 1024)))
            connection.execute(
                "INSERT INTO artifact_kv (artifact_id, viewer, key, value, size, updated_at) VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (artifact_id, viewer, key) DO UPDATE SET value = excluded.value, size = excluded.size, "
                "updated_at = excluded.updated_at", (artifact_id, viewer_key, key, text, size, now))
        return {"key": key, "found": True, "value": value, "updated_at": now}

    def delete(self, artifact_id: str, viewer_key: str, key: str) -> bool:
        with self._db.transaction() as connection:
            return connection.execute("DELETE FROM artifact_kv WHERE artifact_id = ? AND viewer = ? AND key = ?",
                                      (artifact_id, viewer_key, _key(key))).rowcount > 0
