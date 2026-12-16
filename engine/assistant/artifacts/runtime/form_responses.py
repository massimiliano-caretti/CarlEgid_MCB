"""
The responses of a form that collects them (kinds/form_collect.py): sent by anyone who may open the AppliCE, read and
deleted only by its owner and its editors. Kept in the AppliCE's db (db.py), collection RESPONSES, one document a
response: {"answers": {field id: answer}, "submitted_at", "account" (the account id, None for the owner at this
computer), "name" (the account's display name, never an e-mail), "by" (the viewer's key, for the rate limit)}. The
document id starts with the time, so the responses list in the order they came.

  submit(services, opened, answers, files)   checked against the form.md of the AppliCE's CURRENT version
                                (kinds/form_answers.check: required, types, bounds, options, files), within the
                                limits (the form's 'limit:', at most form_text.MAX_RESPONSES; RATE_PER_MINUTE per
                                account); the files go to the asset store only once everything else passed;
                                {"id", "submitted_at"} and nothing else (the respondent never reads the others)
  listing(services, opened, after, limit)    the owner's or an editor's: a page of responses, the count, the limit
  delete(services, opened, response_id)      the owner's or an editor's: the response and its uploaded files
  everything(database, artifact_id)          every response, oldest first (the CSV export: service.export)
  private(collection)                        True for RESPONSES: the db routes refuse it to the other viewers

Nothing is stored for a viewer who has not pressed Submit: the page sends nothing before, and keeps no draft.
"""

from __future__ import annotations

import json
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from engine.assistant.artifacts.runtime.access import Opened, RuntimeRefused, core, require_editor
from engine.assistant.artifacts.runtime.db import ArtifactDatabase
from engine.assistant.artifacts.runtime.files import safe_name
from engine.core.i18n import msg
from engine.core.service_views import ConversationStorage

RESPONSES = "form_responses"
MAX_RESPONSES = 5000               # = kinds/form_text.MAX_RESPONSES (the kinds load only when a form is used)
RATE_PER_MINUTE = 5                # responses of one account in a minute
MAX_UPLOAD_BYTES = 25 * 1024 * 1024    # all the files of one response
PAGE = 200


def private(collection: Any) -> bool:
    return collection == RESPONSES


def _form(services: ConversationStorage, opened: Opened) -> dict:
    """The form of the AppliCE's current version; RuntimeRefused unless it is a form that collects responses."""
    from engine.assistant.artifacts.kinds import form
    from engine.assistant.artifacts.kinds.form_text import collecting
    if opened.artifact.get("kind") != "form":
        raise RuntimeRefused(404, msg("This AppliCE is not a form"))
    reader = getattr(core(services), "read_source", None)
    text = reader(opened.artifact, form.ENTRY) if reader else None
    data = form.load({form.ENTRY: text.decode("utf-8", "replace")}) if text else None
    if data is None or not collecting(data):
        raise RuntimeRefused(409, msg("This form does not collect responses"))
    return data


def _limit(data: dict) -> int:
    return min(data.get("limit") or MAX_RESPONSES, MAX_RESPONSES)


def _count(database: Any, artifact_id: str) -> int:
    found = [row["count"] for row in ArtifactDatabase(database).collections(artifact_id) if row["name"] == RESPONSES]
    return found[0] if found else 0


def _recent(database: Any, artifact_id: str, key: str, now: datetime) -> int:
    since = (now - timedelta(minutes=1)).isoformat()
    found = ArtifactDatabase(database).query(artifact_id, RESPONSES, [{"field": "by", "op": "eq", "value": key},
                                                                      {"field": "submitted_at", "op": "gte",
                                                                       "value": since}], limit=RATE_PER_MINUTE + 1)
    return len(found["documents"])


def submit(services: ConversationStorage, opened: Opened, answers: Any,
           files: dict[str, tuple[str, bytes]] | None = None) -> dict[str, Any]:
    from engine.assistant.artifacts.kinds.form_answers import Refused, check, file_type
    data = _form(services, opened)
    database, artifact_id, now = services.database, opened.artifact_id, datetime.now(timezone.utc)
    if _count(database, artifact_id) >= _limit(data):
        raise RuntimeRefused(409, msg("This form accepts no more responses"))
    if _recent(database, artifact_id, opened.viewer.key, now) >= RATE_PER_MINUTE:
        raise RuntimeRefused(429, msg("Too many responses in a minute: wait a little and send it again"))
    files = {name: sent for name, sent in (files or {}).items() if sent is not None}
    if sum(len(sent[1]) for sent in files.values()) > MAX_UPLOAD_BYTES:
        raise RuntimeRefused(413, msg("File too large"))
    try:
        kept = check(data, answers, files)
    except Refused as refused:
        raise RuntimeRefused(refused.status, refused.message) from None
    backend = core(services)
    for field in data["fields"]:
        if field["type"] == "file" and field["id"] in files:
            name, content = files[field["id"]]
            kind = file_type(name, content, field)
            stored = backend.add_asset(opened.artifact, name=safe_name(name), data=content, content_type=kind,
                                       added_by=opened.viewer.author)
            kept[field["id"]] = {"asset": str(stored.get("id") or ""), "name": safe_name(name), "size": len(content),
                                 "type": kind}
    stamp = now.isoformat()
    response_id = now.strftime("r%Y%m%d%H%M%S%f-") + secrets.token_hex(4)
    document = {"answers": kept, "submitted_at": stamp, "account": opened.viewer.user_id,
                "name": opened.viewer.display_name, "by": opened.viewer.key}
    ArtifactDatabase(database).set(artifact_id, RESPONSES, response_id, document, opened.viewer.author, if_version=0)
    return {"id": response_id, "submitted_at": stamp}


def _shown(document: dict) -> dict[str, Any]:
    data = document["data"]
    return {"id": document["id"], "submitted_at": data.get("submitted_at") or document["created_at"],
            "account": data.get("account"), "name": data.get("name") or "", "answers": data.get("answers") or {}}


def listing(services: ConversationStorage, opened: Opened, after: str | None = None,
            limit: Any = None) -> dict[str, Any]:
    require_editor(opened)
    data = _form(services, opened)
    page = ArtifactDatabase(services.database).list(opened.artifact_id, RESPONSES, after, limit or PAGE)
    return {"responses": [_shown(document) for document in page["documents"]], "next": page["next"],
            "count": _count(services.database, opened.artifact_id), "limit": _limit(data)}


def delete(services: ConversationStorage, opened: Opened, response_id: str) -> bool:
    require_editor(opened)
    store = ArtifactDatabase(services.database)
    found = store.get(opened.artifact_id, RESPONSES, response_id)
    if found is None:
        return False
    remover = getattr(core(services), "remove_asset", None)
    for answer in (found["data"].get("answers") or {}).values():
        if isinstance(answer, dict) and answer.get("asset") and remover:
            remover(opened.artifact, answer["asset"])
    return store.delete(opened.artifact_id, RESPONSES, response_id, opened.viewer.author)


def everything(database: Any, artifact_id: str) -> list[dict[str, Any]]:
    store, found, after = ArtifactDatabase(database), [], None
    while True:
        page = store.list(artifact_id, RESPONSES, after, 500)
        found += [_shown(document) for document in page["documents"]]
        after = page["next"]
        if not after or len(found) >= MAX_RESPONSES:
            return found


def live_json(database: Any, artifact_id: str) -> bytes:
    """Every response as the CSV export reads it (kinds/form.py LIVE)."""
    return json.dumps(everything(database, artifact_id), ensure_ascii=False).encode("utf-8")
