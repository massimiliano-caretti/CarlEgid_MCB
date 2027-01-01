"""
Known folders with spaces written without quotes in a shell command: quoted before the command runs.

The case: `cp downloads/model.onnx /home/user/SOME PROJECTS/myapp/models/` -> "cp: 'PROJECTS/myapp/models/...' does not
exist": bash split the path at the space. A projects folder with a space in its name is met at every copy; the hint
after the failure (base.space_path_hint) cost a step each time and was not always followed.

quote_known_paths(command, folders) -> (command, quoted paths)
  For the shortest prefix of each known folder (project, working folder, data folder...) that holds a space (e.g.
  "/home/user/MY CODE"), every occurrence NOT already inside quotes or escaped ("MY\\ CODE") is taken
  with the path characters that follow it (up to a space, a quote or a shell operator) and put in double quotes; a
  path with "$", "`" or a double quote of its own is left alone (no quoting would keep it literal). The command is
  changed before its permission dialog, so the person approves what runs.
  The text of a here-document is what a file or a program receives, not the command: left as written (else a
  README written with cat <<'EOF' gets quotes around the paths it names), unless a shell reads it (bash <<EOF).
"""

from __future__ import annotations

import re
from pathlib import Path

from engine.tools.framework.base import _quoted_at

PATH_REST = re.compile(r"[^\s'\";|&<>()]*")
HEREDOC = re.compile(r"(?<!<)<<(-?)[ \t]*(?:'([^'\n]+)'|\"([^\"\n]+)\"|\\?([\w.!%+-]+))")
SHELL_READS = re.compile(r"(?:^|[;&|(]|\s)(?:\S*/)?(?:ba|z|da|k)?sh(?:\s+-\S*)*\s*$")


def _space_heads(folders: list[Path | str | None]) -> list[str]:
    heads: list[str] = []
    for folder in folders:
        text = str(folder or "")
        if " " not in text:
            continue
        end = text.find("/", text.index(" "))
        head = text if end < 0 else text[:end]        # through the component that holds the first space
        if head not in heads:
            heads.append(head)
    return sorted(heads, key=len, reverse=True)


def _literal_prefix(path: str, head: int) -> int:
    """Where the literal part of a path ends: a brace expansion or a glob ("{tests,core}", "*.py", "?", "[ab]") stays
    OUTSIDE the quotes, or bash takes it literally (`mkdir -p .../myapp/{tests,core,...}` quoted whole made one folder
    named "{tests,core,...}")."""
    found = next((index for index in range(head, len(path)) if path[index] in "{*?["), len(path))
    return found


def _without_texts(command: str) -> str:
    """The command with the text of its here-documents blanked, every other character in its place."""
    position = 0
    while (found := HEREDOC.search(command, position)) is not None:
        position = found.end()
        body = command.find("\n", position) + 1
        if not body or _quoted_at(command, found.start()):
            continue
        name = re.escape(next(group for group in found.groups()[1:] if group))
        end = re.compile(rf"^{chr(9) + '*' if found.group(1) else ''}{name}$", re.MULTILINE).search(command, body)
        line = command[command.rfind("\n", 0, found.start()) + 1:found.start()]
        if end is not None and not SHELL_READS.search(line):         # None: $((1 << 2)), or a text that never ends
            command = command[:body] + re.sub(r"[^\n]", " ", command[body:end.start()]) + command[end.start():]
    return command


def quote_known_paths(command: str, folders: list[Path | str | None]) -> tuple[str, list[str]]:
    quoted: list[str] = []
    for head in _space_heads(folders):
        line = _without_texts(command)
        start = line.find(head)
        while start >= 0:
            space = start + head.index(" ")
            rest = PATH_REST.match(command, start + len(head))
            end = rest.end() if rest else start + len(head)
            path = command[start:end]
            boundary = start == 0 or command[start - 1] in " \t=:,("
            if boundary and not _quoted_at(line, space) and not any(c in path for c in '$`"'):
                literal = _literal_prefix(path, len(head))
                command = f"{command[:start]}\"{path[:literal]}\"{path[literal:]}{command[end:]}"
                quoted.append(path)
                end += 2
                line = _without_texts(command)
            start = line.find(head, end)
    return command, quoted


__all__ = ["quote_known_paths"]
