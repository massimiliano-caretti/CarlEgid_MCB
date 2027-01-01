"""
Registry of the files read, per chat.

"Read before you edit" rule (as in professional coding assistants):
edit_file agrees to change a file only if the agent has read it in this chat and
the file has not changed since then. It avoids blind edits on content remembered
wrongly or changed in the meantime by the user.

The registry now records full file versions (sha256, size, mtime, inode): see
engine/coding/workspace/file_versions.py. FileReadTracker stays as the historical name.
"""

from __future__ import annotations

from engine.coding.workspace.file_versions import FileVersionRegistry


class FileReadTracker(FileVersionRegistry):
    """Per-chat registry of the file versions read or written (see file_versions.py)."""
