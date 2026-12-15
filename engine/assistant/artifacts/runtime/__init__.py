"""
The runtime capabilities of an artifact (docs/ARTIFACTS.md §4): what a page can do beyond static HTML.

An artifact declares its capabilities when it is published; the viewer injects the bridge `window.carlegid`
(bridge.py) into the sandboxed page, and the interface (interface/js/components/artifact_bridge.js) answers the
page's postMessage calls through the engine's routes (engine/api/routes/files/artifact_runtime.py). Every call is
checked server side against the declaration and the viewer's access (access.py), never trusted from the page.

  storage    per-viewer key-value (storage.py)
  db         the shared document database of the artifact (db.py)
  viewer     who is viewing: {user_id, display_name, is_owner}, never an email (viewer.py)
  ask        one model call with no tools; off until the owner allows it for the artifact (ask.py)
  files      a viewer adds a file to the asset store, the page hands the viewer a file to save (files.py)
  comments   threads on the artifact, with an optional element anchor (comments.py)
  connectors reads through CarlEgid's connectors the artifact names; off until the owner allows each (connectors.py)
  chat_files the page reads a file attached to the artifact's chat, read-only, its owner only (chat_files.py)
  speech     text to speech with CarlEgid's voices, voice cloning for the owner (speech.py, speech_voices.py)
  kernel     a CodiCEBook runs its Python cells on this machine: off by default (interface.notebook_kernel), the
             owner only, each notebook switched on by him with its Run cells switch (kernel.py, kernel_switch.py)

compat.py maps the names chat assistants' artifacts use (window.claude.complete, window.fs.readFile) onto the bridge.

The tables (migration step 15 of the main database) are framework tables keyed by the artifact's id; purge() drops
an artifact's rows (the core's delete removes them
with the artifact, in the same transaction).
"""

from __future__ import annotations

from engine.assistant.artifacts.store import RUNTIME_TABLES
from engine.storage.database import Database

STORAGE = "storage"
DB = "db"
VIEWER = "viewer"
ASK = "ask"
FILES = "files"
COMMENTS = "comments"
CONNECTORS = "connectors"
CHAT_FILES = "chat_files"
SPEECH = "speech"
KERNEL = "kernel"
CAPABILITIES = (STORAGE, DB, VIEWER, ASK, FILES, COMMENTS, CONNECTORS, CHAT_FILES, SPEECH, KERNEL)



def purge(database: Database, artifact_id: str) -> None:
    """Every runtime row of an artifact, removed (the artifact itself was deleted by its owner)."""
    with database.transaction() as connection:
        for table in RUNTIME_TABLES:
            connection.execute(f"DELETE FROM {table} WHERE artifact_id = ?", (artifact_id,))
