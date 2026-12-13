"""
The old canvas documents copied into document artifacts (docs/ARTIFACTS.md §9; the owner, 2026-12-13: one document
editor, not two). With interface.canvas_documents off (the default) the canvas_document tool writes document artifacts
(engine/tools/files/canvas_artifact.py) and every canvas document of before is copied here, automatically:

    report = migrate(services)            # at start-up (engine/app/warm_up.py) and at the first access (ensure)
    artifact_id = artifact_for(database, document_id)      # the artifact a canvas document was copied into, or None

Each canvas document (canvas_documents + canvas_versions) becomes ONE document artifact of the same account, linked to
the same conversation, with every version the canvas kept as an artifact version in the same order (its author kept,
label "Canvas version N · <date>"). The canvas tables are only READ: nothing there is changed or deleted, so a previous
version of CarlEgid still opens them. The table canvas_artifacts (main migration step 38) records document -> artifact
and the last canvas version copied, written after each version, so the copy is idempotent and resumes where a crash
left it:
  - a document already recorded is never copied again;
  - a canvas version newer than the recorded one (written by a previous CarlEgid after a downgrade, or by a recording's
    notes) is added to the artifact as a new version;
  - an artifact the user deleted is not made again.
A document that cannot be copied (a version over the artifact limits) is logged and tried again at the next start; the
others go on. A whole text wrapped in one code fence keeps its fence (the document kind unwraps a fenced document).
"""

from __future__ import annotations

import asyncio
import logging
import re
import threading
from dataclasses import dataclass, field
from typing import Any

from engine.core.ids import utc_now_iso
from engine.core.service_views import ConversationStorage
from engine.storage.database import Database

logger = logging.getLogger(__name__)

ENTRY = "index.md"
KIND = "document"
AUTHORS = ("assistant", "user")
DEFAULT_TITLE = "Document"
# Model-facing / stored text: plain English, not translated (a version label is data)
LABEL = "Canvas version {number} · {date}"
DESCRIPTION = "Copied from the canvas document of this chat"
_LOCK = threading.Lock()
_done = False
_FENCE_RUN = re.compile(r"`+")


@dataclass
class Report:
    """What one run did: documents made, documents given newer versions, versions copied, problems."""
    created: int = 0
    updated: int = 0
    versions: int = 0
    problems: list[str] = field(default_factory=list)

    def text(self) -> str:
        return (f"{self.created} canvas documents copied, {self.updated} updated, {self.versions} versions"
                + (f", {len(self.problems)} left for the next start" if self.problems else ""))


def canvas_on(settings: Any) -> bool:
    """interface.canvas_documents: the old canvas as before (True) or unified into the document artifact (False)."""
    return getattr(getattr(settings, "interface", None), "canvas_documents", False) is True


def _readable(database: Database, table: str) -> bool:
    try:
        database.query(f"SELECT 1 FROM {table} LIMIT 1")          # either file of a split database
        return True
    except Exception:                                # noqa: BLE001 - the table is not there
        return False


def _has_tables(database: Database) -> bool:
    """The canvas tables to read and the record table of step 38 (an older database: nothing to copy into)."""
    return _readable(database, "canvas_documents") and _readable(database, "canvas_artifacts")


def artifact_for(database: Database, document_id: str) -> str | None:
    """The document artifact a canvas document was copied into (None: not copied, or no record table)."""
    try:
        rows = database.query("SELECT artifact_id FROM canvas_artifacts WHERE document_id = ?", (str(document_id),))
    except Exception:                                # noqa: BLE001 - an engine without step 38
        return None
    return rows[0]["artifact_id"] if rows else None


def document_for(database: Database, artifact_id: str) -> str | None:
    """The canvas document an artifact was copied from (None: it was not)."""
    try:
        rows = database.query("SELECT document_id FROM canvas_artifacts WHERE artifact_id = ?", (str(artifact_id),))
    except Exception:                                # noqa: BLE001
        return None
    return rows[0]["document_id"] if rows else None


def kept_text(content: str) -> str:
    """The canvas text as the document kind keeps it: a text that is one whole code fence is wrapped in a longer fence,
    so the kind's unwrapping gives back exactly the canvas text."""
    from engine.assistant.artifacts.kinds.lenient import strip_fences
    text = content if isinstance(content, str) else str(content or "")
    if strip_fences(text) == text:
        return text
    longest = max((len(run) for run in _FENCE_RUN.findall(text)), default=0)
    fence = "`" * max(4, longest + 1)
    return f"{fence}\n{text}\n{fence}"


def _label(version: dict) -> str:
    return LABEL.format(number=int(version["number"]), date=str(version.get("created_at") or "")[:10])


def _author(version: dict) -> str:
    return version["author"] if version.get("author") in AUTHORS else "assistant"


def _versions(database: Database, document_id: str, after: int = 0) -> list[dict]:
    return [dict(row) for row in database.query(
        "SELECT number, content, author, note, created_at FROM canvas_versions WHERE document_id = ? AND number > ? "
        "ORDER BY number", (document_id, int(after)))]


def _record(database: Database, document_id: str, artifact_id: str, number: int, first: bool) -> None:
    now = utc_now_iso()
    with database.transaction() as connection:
        if first:
            connection.execute("INSERT OR IGNORE INTO canvas_artifacts (document_id, artifact_id, canvas_version, "
                               "migrated_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                               (document_id, artifact_id, int(number), now, now))
        else:
            connection.execute("UPDATE canvas_artifacts SET canvas_version = ?, updated_at = ? WHERE document_id = ?",
                               (int(number), now, document_id))


def copy_document(services: ConversationStorage, document: dict, report: Report | None = None) -> str | None:
    """One canvas document into its artifact (made, or given the canvas versions it does not have yet); the artifact's
    id, None when it has nothing to copy or its artifact was deleted."""
    from engine.assistant.artifacts.service import Viewer, artifact_service
    from engine.assistant.artifacts.store import ArtifactError

    report = report if report is not None else Report()
    database, document_id = services.database, str(document["id"])
    rows = database.query("SELECT artifact_id, canvas_version FROM canvas_artifacts WHERE document_id = ?",
                          (document_id,))
    service = artifact_service(services)
    owner = Viewer(user_id=document.get("user_id"), local=True)
    artifact_id, done = (rows[0]["artifact_id"], int(rows[0]["canvas_version"])) if rows else (None, 0)
    if artifact_id is not None and service.store.get(artifact_id) is None:
        return None                                   # the user deleted the copy: never made again
    pending = _versions(database, document_id, done)
    if not pending:
        return artifact_id
    title = str(document.get("title") or "").strip() or DEFAULT_TITLE
    try:
        if artifact_id is None:
            first = pending.pop(0)
            made = service.create(owner, title, [{"path": ENTRY, "content": kept_text(first["content"])}], KIND,
                                  description=DESCRIPTION, conversation_id=document.get("conversation_id"),
                                  author=_author(first), label=_label(first))
            artifact_id = made["id"]
            _record(database, document_id, artifact_id, first["number"], first=True)
            report.created += 1
            report.versions += 1
        elif pending:
            report.updated += 1
        for version in pending:
            service.publish(artifact_id, owner, [{"path": ENTRY, "content": kept_text(version["content"])}],
                            _author(version), _label(version))
            _record(database, document_id, artifact_id, version["number"], first=False)
            report.versions += 1
    except ArtifactError as error:
        report.problems.append(f"{document_id}: {error.message}")
        logger.warning("Canvas document %s not copied into an artifact: %s", document_id, error.message)
    return artifact_id


def migrate(services: ConversationStorage) -> Report:
    """Every canvas document copied (see the module doc); nothing with the old canvas on or without the tables."""
    report = Report()
    if canvas_on(services.settings) or not _has_tables(services.database):
        return report
    documents = [dict(row) for row in services.database.query(
        "SELECT id, conversation_id, user_id, title, created_at FROM canvas_documents ORDER BY created_at, id")]
    for document in documents:
        try:
            copy_document(services, document, report)
        except Exception as exc:                     # noqa: BLE001 - one document never stops the others
            report.problems.append(f"{document['id']}: {type(exc).__name__}")
            logger.warning("Canvas document %s not copied into an artifact: %s", document["id"], exc)
    if report.created or report.versions or report.problems:
        logger.info("Canvas documents into artifacts: %s", report.text())
    return report


def ensure(services: ConversationStorage) -> None:
    """The copy run once in this process (the first access before the start-up step ended); later calls cost nothing."""
    global _done
    if _done:
        return
    with _LOCK:
        if not _done:
            report = migrate(services)
            _done = not report.problems


def copied_into(services: ConversationStorage, document_id: str) -> str | None:
    """The artifact a canvas document lives in now (copied first when it was not yet); None with the old canvas on."""
    if canvas_on(services.settings):
        return None
    ensure(services)
    return artifact_for(services.database, document_id) or copy_now(services, document_id)


def copy_now(services: ConversationStorage, document_id: str) -> str | None:
    """A canvas document written while the old canvas is off (a recording's notes) copied at once: its artifact id."""
    if canvas_on(services.settings) or not _has_tables(services.database):
        return None
    rows = services.database.query("SELECT id, conversation_id, user_id, title, created_at FROM canvas_documents "
                                   "WHERE id = ?", (str(document_id),))
    return copy_document(services, dict(rows[0])) if rows else None


def copy_notes(services: ConversationStorage, document_id: str) -> str | None:
    """copy_now for a recording's notes, never failing the recording (an engine without the artifacts store, a test
    service without a database: nothing copied, the canvas document stays as it was written)."""
    if getattr(services, "database", None) is None:
        return None
    try:
        return copy_now(services, document_id)
    except Exception as exc:                         # noqa: BLE001 - the notes are saved either way
        logger.warning("Recording notes %s not copied into an artifact: %s", document_id, exc)
        return None


async def at_start(services: ConversationStorage) -> str:
    """The start-up step: the copy in a worker thread; what it did."""
    global _done
    report = await asyncio.to_thread(migrate, services)
    _done = _done or not report.problems
    return report.text() if (report.created or report.versions or report.problems) else ""


def reset_for_tests() -> None:
    """Forgets that this process already ran the copy (tests run it on several databases)."""
    global _done
    _done = False


__all__ = ["Report", "artifact_for", "at_start", "canvas_on", "copied_into", "copy_document", "copy_notes", "copy_now",
           "document_for", "ensure",
           "kept_text", "migrate"]
