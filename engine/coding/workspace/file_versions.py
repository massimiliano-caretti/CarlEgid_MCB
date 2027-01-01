"""
Versions of the files read and written, per chat.

Every time a tool reads or writes a file (read_file, edit_file, multi_edit,
write_file, try_candidates) the version it saw is recorded: sha256 of the
content, size, modification time (ns) and inode. Before changing a file the
chat has seen, the current version is compared with the recorded one: if
another program (the user in VS Code, a formatter, git, a script) changed it in
the meantime, the change is refused until the file is read again. Without the
check an edit computed on the old text could silently undo the user's work.

The comparison is cheap: when size, mtime, ctime and inode are unchanged the
file is considered the same; otherwise the content hash decides (a "touch" or an
editor saving identical text is not a change).

Rules:
  - edit_file / multi_edit / write_file over an existing file: the chat must have
    read it ("read before you edit", as before) and it must not have changed since
  - files of another chat or of an arena worktree are separate entries (keys are the
    real paths, the registry is per chat)
  - undo (restore points) and arena "apply" forget the chat's entries: the restored
    files must be read again
"""

from __future__ import annotations

import hashlib
import os
import re
import threading
from dataclasses import dataclass
from pathlib import Path

CHANGED_MESSAGE = ("file changed since it was last read (by you, VS Code or another program): "
                   "read it again before editing")


@dataclass(frozen=True)
class FileVersion:
    sha256: str
    size: int
    mtime_ns: int
    inode: int
    ctime_ns: int = 0

    @classmethod
    def of(cls, path: Path, data: bytes | None = None) -> "FileVersion | None":
        """Current version of the file (data = its content when already in memory)."""
        try:
            info = os.stat(path)
            if data is None:
                data = Path(path).read_bytes()
        except OSError:
            return None
        return cls(hashlib.sha256(data).hexdigest(), info.st_size, info.st_mtime_ns, info.st_ino, info.st_ctime_ns)

    def same_metadata(self, info: os.stat_result) -> bool:
        return (self.size, self.mtime_ns, self.inode, self.ctime_ns) == (info.st_size, info.st_mtime_ns, info.st_ino,
                                                                         info.st_ctime_ns)


EXCERPT_RANGE = re.compile(r"^Current .* lines (\d+)-(\d+) of \d+ \(after the edit\):$", re.MULTILINE)
MAX_RANGES = 32                     # ranges of lines remembered per file
MAX_SEEN = 200                      # files of a chat saved with its durable task state


class FileVersionRegistry:
    def __init__(self):
        self._versions: dict[str, dict[Path, FileVersion]] = {}     # chat -> {real path: version seen}
        # chat -> {real path: (sha256, ranges of lines shown)}
        self._lines: dict[str, dict[Path, tuple[str, list[tuple[int, int]]]]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _key(path: Path) -> Path:
        return Path(os.path.realpath(path))

    def record(self, conversation_id: str, path: Path, data: bytes | None = None) -> None:
        """The chat has just read or written the file: its current version is the one it knows."""
        key = self._key(path)
        version = FileVersion.of(key, data)
        if version is None:
            return
        with self._lock:
            self._versions.setdefault(conversation_id, {})[key] = version

    def version(self, conversation_id: str, path: Path) -> FileVersion | None:
        with self._lock:
            return self._versions.get(conversation_id, {}).get(self._key(path))

    def saw_lines(self, conversation_id: str, path: Path, first: int, last: int) -> None:
        """The chat has been shown these numbered lines of the version it knows (agent.edit_line_ranges)."""
        key, version = self._key(path), self.version(conversation_id, path)
        if version is None:
            return
        with self._lock:
            known = self._lines.setdefault(conversation_id, {})
            sha, ranges = known.get(key, ("", []))
            kept = ranges if sha == version.sha256 else []
            known[key] = (version.sha256, [*kept, (first, last)][-MAX_RANGES:])

    def saw_excerpt(self, conversation_id: str, path: Path, excerpt: str) -> None:
        """The numbered excerpt of an edit result shows lines too (an excerpt with a gap does not count)."""
        if "edited lines omitted" not in excerpt:
            for first, last in EXCERPT_RANGE.findall(excerpt):
                self.saw_lines(conversation_id, path, int(first), int(last))

    def lines_seen(self, conversation_id: str, path: Path, first: int, last: int) -> bool:
        """Every line first..last was shown to the chat, in the version it still knows."""
        version = self.version(conversation_id, path)
        with self._lock:
            sha, ranges = self._lines.get(conversation_id, {}).get(self._key(path), ("", []))
        if version is None or sha != version.sha256:
            return False
        reached = first
        for start, end in sorted(ranges):
            if start <= reached <= end:
                reached = end + 1
        return reached > last

    def changed_since_read(self, conversation_id: str, path: Path) -> str | None:
        """
        CHANGED_MESSAGE if the chat has seen the file and it changed afterwards, otherwise None
        (also when the chat never saw it, or the file no longer exists).
        """
        key = self._key(path)
        seen = self.version(conversation_id, key)
        if seen is None:
            return None
        try:
            info = os.stat(key)
        except OSError:
            return None
        if seen.same_metadata(info):
            return None
        current = FileVersion.of(key)
        if current is None:
            return None
        if current.sha256 == seen.sha256:
            with self._lock:                                  # same text (touch, identical save): refresh the entry
                self._versions.setdefault(conversation_id, {})[key] = current
            return None
        return f"{CHANGED_MESSAGE} ({Path(path).name})"

    def problem_before_edit(self, conversation_id: str, path: Path) -> str | None:
        """None if the file can be edited, otherwise what the agent must do first."""
        if self.version(conversation_id, path) is None:
            return f"read the file first with read_file ({Path(path).name}): only what has been read can be edited"
        return self.changed_since_read(conversation_id, path)

    def seen(self, conversation_id: str) -> dict[str, str]:
        """The files the chat knows, {real path: sha256} (the newest MAX_SEEN): saved with the turn's durable state."""
        with self._lock:
            known = list(self._versions.get(conversation_id, {}).items())[-MAX_SEEN:]
        return {str(path): version.sha256 for path, version in known}

    def restore(self, conversation_id: str, seen: dict) -> int:
        """
        After an engine restart: the files the chat knew before it, each only if its text is still the one the chat
        saw (a file changed meanwhile must be read again, as without the restart). Returns how many were restored.
        """
        restored = 0
        for path, sha in (seen or {}).items():
            current = FileVersion.of(self._key(Path(path)))
            if current is not None and current.sha256 == sha and self.version(conversation_id, Path(path)) is None:
                with self._lock:
                    self._versions.setdefault(conversation_id, {})[self._key(Path(path))] = current
                restored += 1
        return restored

    def forget(self, conversation_id: str, paths) -> None:
        """Forgets some files (e.g. restored by an undo): they must be read again."""
        with self._lock:
            known = self._versions.get(conversation_id, {})
            for path in paths:
                known.pop(self._key(Path(path)), None)

    def forget_conversation(self, conversation_id: str) -> None:
        with self._lock:
            self._versions.pop(conversation_id, None)
            self._lines.pop(conversation_id, None)
