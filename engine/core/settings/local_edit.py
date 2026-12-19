"""
Values written into the owner's config/settings.local.yaml as TEXT (UNS-17: the llama.cpp switches of Settings), the
same discipline as engine/integrations/external_import/local_settings.py (agent.permission_rules):

  - only the lines of the changed keys are replaced (a trailing comment kept) or added; every other line and comment
    stays byte for byte; a flow value met on the way (`draft: {type: x, path: y}`) is rewritten in flow style;
  - the new text is parsed again and must equal the old values with exactly those keys changed, else nothing is
    written (an anchor, a file that is not a mapping, a shape this editor does not understand);
  - a copy of the old file is kept first (<backup_dir>/settings.local.yaml.<stamp>.before-<tag>, the file's own
    permissions), then the new text replaces it atomically through a temporary file of its own;
  - the whole read-modify-write runs under ONE lock (rewrite(): this process's threads and other processes, a lock
    file beside the settings), and the file is read again just before the write: two saves of different keys at the
    same moment keep both, a change made meanwhile outside the lock is edited again, never overwritten (CRIT-3).

remove_local_values takes keys out the same way (EV-10, the Setup check's reset): only the key's lines go, with the
mappings it leaves empty, so the defaults of settings.yaml apply again; a key written in flow style is refused.
"""

from __future__ import annotations

import copy
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Sequence

import yaml

from engine.core.i18n import msg
from engine.core.platform import file_lock

Change = tuple[Sequence[str], Any]               # (path of keys, new value)
LOCK_TIMEOUT_S = 30.0                            # how long a save waits for another writer of the file
EDIT_ATTEMPTS = 5                                # reads again when the file changed under the edit (then refused)
KEY_LINE = re.compile(r"""^(?P<indent>\ *)(?P<key>"(?:[^"\\]|\\.)*"|'(?:[^']|'')*'|(?:[^\s#:'"{\[\-]|-(?=\S))"""
                      r"""(?:[^#:\n]|:(?=\S))*?)\s*:(?:[ \t]+(?P<rest>[^\n]*?))?[ \t]*\n?$""")


# --------------------------------------------------------------------------- #
# Lines
# --------------------------------------------------------------------------- #

def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _content(line: str) -> bool:
    stripped = line.strip()
    return bool(stripped) and not stripped.startswith("#")


def _key(token: str) -> str:
    return str(yaml.safe_load(token)) if token[:1] in "\"'" else token.strip()


def _scalar(value: Any) -> str:
    dumped = yaml.safe_dump(value, default_flow_style=True, sort_keys=False, allow_unicode=True, width=10 ** 6)
    return dumped.removesuffix("...\n").strip()


def _comment(rest: str, old: Any) -> str:
    """The trailing comment of `key: <value>  # note` (with its spaces), "" when there is none."""
    if rest.startswith("#"):
        return " " + rest
    for match in re.finditer(r"(?<=[ \t])#", rest):
        value = rest[:match.start()].rstrip()
        try:
            if yaml.safe_load(f"x: {value}") == {"x": old}:
                return rest[len(value):]
        except yaml.YAMLError:
            continue
    return ""


def _render(indent: str, token: str, value: Any, flow: bool, comment: str) -> list[str]:
    if not isinstance(value, (dict, list)) or not value or flow:
        return [f"{indent}{token}: {_scalar(value)}{comment}\n"]
    block = yaml.safe_dump(value, default_flow_style=False, sort_keys=False, allow_unicode=True, width=1000)
    return [f"{indent}{token}:{comment}\n"] + [f"{indent}  {line}\n" for line in block.splitlines()]


def _block(key: str, value: Any, indent: int) -> list[str]:
    dumped = yaml.safe_dump({key: value}, default_flow_style=False, sort_keys=False, allow_unicode=True, width=1000)
    return [" " * indent + line + "\n" for line in dumped.splitlines()]


def _node_end(lines: list[str], index: int, end: int) -> int:
    """The end of the value of the key at `index` (blank lines and comments before the next key stay with it)."""
    stop = next((i for i in range(index + 1, end) if _content(lines[i]) and _indent(lines[i]) <= _indent(lines[index])),
                end)
    while stop > index + 1 and not _content(lines[stop - 1]):
        stop -= 1
    return stop


# --------------------------------------------------------------------------- #
# One change
# --------------------------------------------------------------------------- #

def _get(tree: Any, keys: Sequence[str]) -> Any:
    for key in keys:
        tree = tree.get(key) if isinstance(tree, dict) else None
    return tree


def _nested(keys: Sequence[str], value: Any) -> Any:
    for key in reversed(keys):
        value = {key: value}
    return value


def _set(tree: dict, keys: Sequence[str], value: Any) -> None:
    for key in keys[:-1]:
        child = tree.get(key)
        if child is None:
            child = tree[key] = {}
        if not isinstance(child, dict):
            raise ValueError(key)
        tree = child
    tree[keys[-1]] = value


def _apply(lines: list[str], keys: Sequence[str], value: Any, before: dict) -> list[str]:
    start, end, indent = -1, len(lines), -1          # the children of the current mapping: lines (start, end)
    for depth, key in enumerate(keys):
        children = [i for i in range(start + 1, end) if _content(lines[i]) and _indent(lines[i]) > indent]
        child_indent = _indent(lines[children[0]]) if children else max(0, indent + 2)
        found = None
        for i in children:
            match = KEY_LINE.match(lines[i]) if _indent(lines[i]) == child_indent else None
            if match and _key(match["key"]) == key:
                found = (i, match)
                break
        if found is None:                            # a new key: last of its mapping (a new section: at the end)
            block = _block(key, _nested(keys[depth + 1:], value), child_indent)
            if start < 0:
                return lines + (["\n"] if lines and lines[-1].strip() else []) + block
            return lines[:end] + block + lines[end:]
        i, match = found
        rest = match["rest"] or ""
        stop = _node_end(lines, i, end)
        if depth == len(keys) - 1 or (rest and not rest.startswith("#")):
            old = _get(before, keys[:depth + 1])
            new = value if depth == len(keys) - 1 else _merged(old, keys[depth + 1:], value)
            rendered = _render(match["indent"], match["key"], new, rest.startswith(("{", "[")), _comment(rest, old))
            return lines[:i] + rendered + lines[stop:]
        start, end, indent = i, stop, _indent(lines[i])
    return lines


def _merged(old: Any, keys: Sequence[str], value: Any) -> Any:
    merged = copy.deepcopy(old) if isinstance(old, dict) else {}
    _set(merged, keys, value)
    return merged


# --------------------------------------------------------------------------- #
# The write
# --------------------------------------------------------------------------- #

def edited_text(text: str, changes: Sequence[Change]) -> str:
    """`text` with every change applied (ValueError when the result would not be exactly those changes)."""
    try:
        old = yaml.safe_load(text) if text.strip() else {}
        if old is None:                              # only comments (a staging copy's, a fresh install's): empty
            old = {}
    except yaml.YAMLError:
        old = None
    if not isinstance(old, dict):
        raise ValueError("not a mapping")
    expected = copy.deepcopy(old)
    lines = text.splitlines(keepends=True)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    for keys, value in changes:
        before = copy.deepcopy(expected)
        _set(expected, list(keys), value)
        lines = _apply(lines, list(keys), value, before)
    updated = "".join(lines)
    try:
        parsed = yaml.safe_load(updated)
    except yaml.YAMLError:
        parsed = None
    if parsed != expected:
        raise ValueError("the edited text does not read back as the change")
    return updated


def _find(lines: list[str], keys: Sequence[str]) -> list[tuple[int, int]]:
    """(line, end of its value) of every key of the path, outermost first; [] when the path is not written in block
    style (a key missing, or a flow value met on the way: ValueError)."""
    start, end, indent, found = -1, len(lines), -1, []
    for depth, key in enumerate(keys):
        children = [i for i in range(start + 1, end) if _content(lines[i]) and _indent(lines[i]) > indent]
        child_indent = _indent(lines[children[0]]) if children else -1
        hit = next((i for i in children if _indent(lines[i]) == child_indent and (m := KEY_LINE.match(lines[i]))
                    and _key(m["key"]) == key), None)
        if hit is None:
            return []
        rest = KEY_LINE.match(lines[hit])["rest"] or ""
        if depth < len(keys) - 1 and rest and not rest.startswith("#"):
            raise ValueError("a flow value on the way")
        stop = _node_end(lines, hit, end)
        found.append((hit, stop))
        start, end, indent = hit, stop, _indent(lines[hit])
    return found


def removed_text(text: str, keys: Sequence[str]) -> str:
    """`text` without the key at `keys` (its comment lines kept); a mapping left empty by it goes too, so the
    defaults of settings.yaml apply again. ValueError when the result would not be exactly that removal."""
    try:
        old = yaml.safe_load(text) if text.strip() else {}
    except yaml.YAMLError:
        old = None
    if not isinstance(old if old is not None else {}, dict):
        raise ValueError("not a mapping")
    expected = copy.deepcopy(old or {})
    lines = text.splitlines(keepends=True)
    found = _find(lines, keys)
    if not found:
        return text
    parents = [expected]
    for key in keys[:-1]:
        parents.append(parents[-1][key])
    del parents[-1][keys[-1]]
    depth = len(keys) - 1
    while depth > 0 and parents[depth] == {}:          # an emptied mapping goes with its key
        del parents[depth - 1][keys[depth - 1]]
        depth -= 1
    line, stop = found[depth]
    updated = "".join(lines[:line] + lines[stop:])
    try:
        parsed = yaml.safe_load(updated) if updated.strip() else {}
    except yaml.YAMLError:
        parsed = None
    if (parsed or {}) != expected:
        raise ValueError("the edited text does not read back as the removal")
    return updated


def remove_local_values(keys_list: Sequence[Sequence[str]], path: Path, backup_dir: Path, tag: str) -> Path | None:
    """Removes the keys from the local settings file, the same guarded way as write_local_values (a backup of the old
    file first); the backup's path, None when nothing was there to remove. ValueError: the file untouched."""
    def removed(text: str) -> str:
        updated = text
        try:
            for keys in keys_list:
                updated = removed_text(updated, list(keys))
        except (ValueError, KeyError, TypeError):
            raise ValueError(msg("{file} is not in a shape CarlEgid can edit safely: nothing was written",
                                 file=path.name)) from None
        return updated

    return rewrite(path, removed, backup_dir, tag)


def write_local_values(changes: Sequence[Change], path: Path, backup_dir: Path, tag: str) -> Path | None:
    """
    Applies the changes to the local settings file (created when missing). Returns the backup of the old file (None
    when there was none to keep, or nothing changed); ValueError, with the file untouched, when it cannot be done
    safely.
    """
    def changed(text: str) -> str:
        try:
            return edited_text(text, changes)
        except ValueError:
            raise ValueError(msg("{file} is not in a shape CarlEgid can edit safely: nothing was written",
                                 file=path.name)) from None

    return rewrite(path, changed, backup_dir, tag)


# --------------------------------------------------------------------------- #
# One writer at a time (CRIT-3)
# --------------------------------------------------------------------------- #

def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8") if path.exists() else ""
    except OSError as exc:
        raise ValueError(msg("{file} could not be read: {error}", file=path.name, error=str(exc)[:200])) from None


def rewrite(path: Path, edit: Callable[[str], str], backup_dir: Path | None, tag: str) -> Path | None:
    """
    The one read-modify-write of the local settings file, for every writer (these functions, agent.permission_rules):
    under one lock held for the whole of it (this process's threads and other processes alike, a lock file beside the
    settings), the text read, edited, then checked again just before the write: a file changed meanwhile by a writer
    outside the lock (the owner's editor) is read and edited again, never overwritten. Two saves of different keys at
    the same moment keep both. Returns the backup of the old file (None: none kept, or nothing changed).
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with file_lock.held(path.with_name(f".{path.name}.lock"), LOCK_TIMEOUT_S):
            for _ in range(EDIT_ATTEMPTS):
                text = _read(path)
                updated = edit(text)
                if updated == text:
                    return None
                if _read(path) != text:                  # changed under us: edited again from what is there now
                    continue
                return _replace(path, text, updated, backup_dir, tag)
    except TimeoutError:
        raise ValueError(msg("{file} is being saved by another writer: nothing was written, try again",
                             file=path.name)) from None
    raise ValueError(msg("{file} kept changing while CarlEgid edited it: nothing was written", file=path.name))


def _replace(path: Path, text: str, updated: str, backup_dir: Path | None, tag: str) -> Path | None:
    backup = None
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o600
    if path.exists() and backup_dir is not None:
        backup_dir.mkdir(parents=True, exist_ok=True)
        stem = f"{path.name}.{time.strftime('%Y%m%d-%H%M%S')}.before-{tag}"
        for number in range(1000):                       # two saves in the same second: two backups, none overwritten
            backup = backup_dir / (stem if number == 0 else f"{stem}.{number}")
            try:
                descriptor = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
                break
            except FileExistsError:
                continue
        else:
            raise ValueError(msg("{file} could not be backed up: nothing was written", file=path.name))
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.chmod(backup, mode)
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(updated)
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    return backup
