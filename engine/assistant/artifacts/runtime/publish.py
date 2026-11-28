"""
The page saves a new version of its own artifact (window.carlegid.publish): a design edited in the page, a document
edited in place (docs/ARTIFACTS.md §1: a version's author "page", §5 design).

Only the artifact's owner or an account it is shared with as an editor (members.py) may publish from the page (a
link's viewer never changes the artifact); the
version is made by the artifacts core (access.core(...).publish) with the author "page". Checked here first: text
files only, at most MAX_FILES, each at most MAX_FILE_BYTES, relative paths without a folder climb, a short label.
"""

from __future__ import annotations

import re
from typing import Any

from engine.assistant.artifacts.runtime.access import Opened, RuntimeRefused, core, require_editor
from engine.core.i18n import msg
from engine.core.service_views import ConversationStorage

AUTHOR_PAGE = "page"
MAX_FILES = 255
MAX_FILE_BYTES = 16 * 1024 * 1024
MAX_LABEL_CHARS = 60
PATH = re.compile(r"^(?!/)(?!.*(^|/)\.\.?(/|$))[A-Za-z0-9_.@+ -]{1,128}(/[A-Za-z0-9_.@+ -]{1,128}){0,7}$")


def check_files(files: Any) -> dict[str, str | None]:
    """{path: text} (None removes the file), else RuntimeRefused."""
    if not isinstance(files, dict) or not files or len(files) > MAX_FILES:
        raise RuntimeRefused(400, msg("A publish holds 1-{limit} files", limit=MAX_FILES))
    for path, content in files.items():
        if not isinstance(path, str) or not PATH.match(path):
            raise RuntimeRefused(400, msg("Not a valid file path: {path}", path=str(path)[:80]))
        if content is not None and not isinstance(content, str):
            raise RuntimeRefused(400, msg("A published file is text"))
        if content is not None and len(content.encode("utf-8")) > MAX_FILE_BYTES:
            raise RuntimeRefused(413, msg("File too large"))
    return files


def publish_from_page(services: ConversationStorage, opened: Opened, files: Any, label: Any) -> dict[str, Any]:
    """The new version {version} of the artifact, published by its owner's (or an editor's) page."""
    require_editor(opened)
    checked = check_files(files)
    text = (label if isinstance(label, str) else "").strip()[:MAX_LABEL_CHARS]
    made = core(services).publish(opened.artifact, files=checked, label=text, author=AUTHOR_PAGE,
                                  user_id=opened.viewer.user_id)
    version = made.get("version", made.get("current_version")) if isinstance(made, dict) else made
    return {"version": int(version) if isinstance(version, int) else 0}
