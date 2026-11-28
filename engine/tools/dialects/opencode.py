"""
The OpenCode dialect: the built-in tools of the OpenCode coding agent (npm opencode-ai, checked against the tool
definitions inside its 1.19.6 binary), for models fine-tuned inside OpenCode.

Interface kept EXACT: the tool names bash, read, write, edit, grep, glob; their parameter names, JSON types (offset,
limit and timeout are integers) and required lists (write lists content before filePath, as OpenCode does); the shapes
of the result texts (read: <path> / <type> / <content> with "N: line" rows and "(Showing lines a-b of N. Use offset=K to
continue.)" or "(End of file - total N lines)"; bash: the output alone or "(no output)", no exit code; edit "Edit applied
successfully."; write "Wrote file successfully."; grep "Found N matches" with "path:" and "  Line N: text" rows; glob the
paths; "No files found"). Descriptions are CarlEgid's wording of the same facts.

OpenCode has no listing tool (its read lists a folder) and no multi-edit; its apply_patch ({patchText}, the "*** Begin
Patch" format) is not offered as a standard tool: CarlEgid's own apply_patch keeps its name and schema in dual mode.
"""

from __future__ import annotations

import posixpath

from engine.tools.dialects import carlegid_results as results
from engine.tools.dialects.base import Dialect, StandardTool
from engine.tools.dialects.translate import boolean, flag, obj, pruned, string, whole
from engine.tools.framework.definition import ToolDefinition

MATCH_LIMIT = 100


def integer(text: str, exclusive: bool = False) -> dict:
    """OpenCode's integer fields: offset / limit >= 0, timeout > 0."""
    return {"type": "integer", ("exclusiveMinimum" if exclusive else "minimum"): 0, "description": text}


# --------------------------------------------------------------------------- #
# read
# --------------------------------------------------------------------------- #

READ = ToolDefinition(
    name="read",
    description=("Reads a file (or lists a folder) from the local filesystem. Up to 2000 lines from the given line "
                 "are shown, each line prefixed with its number; offset and limit read a part of a long file."),
    input_schema=obj({"filePath": string("The absolute path of the file or folder to read"),
                      "offset": integer("The line to start reading from (1-indexed)"),
                      "limit": integer("The largest number of lines to read (default 2000)")}, ["filePath"]))


def _read_in(arguments: dict, offered: frozenset) -> tuple[str, dict]:
    offset = whole(arguments.get("offset"), low=1)
    return "read_file", pruned({"path": arguments.get("filePath"), "start_line": offset if offset and offset > 1 else None,
                                "max_lines": whole(arguments.get("limit"), low=1)})


def _read_out(tool: str, arguments: dict) -> dict:
    start = whole(arguments.get("start_line"))
    return pruned({"filePath": arguments.get("path"), "offset": start if start and start > 1 else None,
                   "limit": whole(arguments.get("max_lines"))})


def _read_render(tool: str, arguments: dict, output: str) -> str:
    read = results.numbered_read(output)
    if read is None:
        return output
    rows = [f"{read.start + index}: {line}" for index, line in enumerate(read.lines)]
    if read.end < read.total:
        tail = f"(Showing lines {read.start}-{read.end} of {read.total}. Use offset={read.end + 1} to continue.)"
    else:
        tail = f"(End of file - total {read.total} lines)"
    text = "\n".join([f"<path>{arguments.get('path')}</path>", "<type>file</type>", "<content>", *rows, "", tail,
                      "</content>"])
    return "\n\n".join([text, *read.notes]) if read.notes else text


# --------------------------------------------------------------------------- #
# bash
# --------------------------------------------------------------------------- #

BASH = ToolDefinition(
    name="bash",
    description=("Runs a shell command and gives back its output. An optional timeout is in milliseconds; workdir "
                 "runs the command in another folder (use it instead of 'cd')."),
    input_schema=obj({"command": string("The command to run"),
                      "timeout": integer("Optional timeout in milliseconds", exclusive=True),
                      "workdir": string("The folder to run the command in (default: the current folder); use it "
                                        "instead of 'cd' commands.")}, ["command"]))


def _bash_in(arguments: dict, offered: frozenset) -> tuple[str, dict]:
    timeout = whole(arguments.get("timeout"))
    seconds = min(3600, max(5, -(-timeout // 1000))) if timeout and timeout > 0 else None
    return "run_shell", pruned({"command": arguments.get("command"), "cwd": arguments.get("workdir"),
                                "timeout_s": seconds})


def _bash_out(tool: str, arguments: dict) -> dict:
    seconds = whole(arguments.get("timeout_s"))
    return pruned({"command": arguments.get("command"), "timeout": seconds * 1000 if seconds else None,
                   "workdir": arguments.get("cwd")})


def _bash_render(tool: str, arguments: dict, output: str) -> str:
    shell = results.shell_result(output)
    if shell is None:
        return output
    text = shell.body.rstrip("\n") or "(no output)"
    if shell.notes:
        text += "\n\n<shell_metadata>\n" + "\n".join(shell.notes) + "\n</shell_metadata>"
    return text


# --------------------------------------------------------------------------- #
# write / edit
# --------------------------------------------------------------------------- #

WRITE = ToolDefinition(
    name="write",
    description="Writes a file to the local filesystem, replacing it when it exists.",
    input_schema=obj({"content": string("What the file will contain"),
                      "filePath": string("The absolute path of the file to write (absolute, not relative)")},
                     ["content", "filePath"]))


def _write_in(arguments: dict, offered: frozenset) -> tuple[str, dict]:
    return "write_file", pruned({"path": arguments.get("filePath"), "content": arguments.get("content")})


def _write_out(tool: str, arguments: dict) -> dict:
    return {"content": arguments.get("content"), "filePath": arguments.get("path")}


def _done(line: str, output: str) -> str:
    notes = results.write_notes(output)
    return output if notes is None else (f"{line}\n\n{notes}" if notes else line)


EDIT = ToolDefinition(
    name="edit",
    description=("Replaces exact text in one file. oldString must occur once in the file unless replaceAll is true, "
                 "and newString must differ from it."),
    input_schema=obj({"filePath": string("The absolute path of the file to change"),
                      "oldString": string("The text to replace"),
                      "newString": string("The text that replaces it (different from oldString)"),
                      "replaceAll": boolean("Replace every occurrence of oldString (default false)")},
                     ["filePath", "oldString", "newString"]))


def _edit_in(arguments: dict, offered: frozenset) -> tuple[str, dict]:
    return "edit_file", pruned({"path": arguments.get("filePath"), "old_text": arguments.get("oldString"),
                                "new_text": arguments.get("newString"),
                                "replace_all": flag(arguments.get("replaceAll"))})


def _edit_out(tool: str, arguments: dict) -> dict:
    if tool == "multi_edit":                          # a CarlEgid-made multi edit: its first replacement
        first = next(iter(arguments.get("edits") or []), {}) or {}
        arguments = {"path": arguments.get("path"), **first}
    return pruned({"filePath": arguments.get("path"), "oldString": arguments.get("old_text"),
                   "newString": arguments.get("new_text"), "replaceAll": arguments.get("replace_all")})


# --------------------------------------------------------------------------- #
# grep / glob
# --------------------------------------------------------------------------- #

GREP = ToolDefinition(
    name="grep",
    description=("Searches file contents with a regular expression and gives back the matching lines grouped by "
                 "file (at most 100 matches); include filters the files by a glob pattern."),
    input_schema=obj({"pattern": string("The regular expression to search for in file contents"),
                      "path": string("The folder to search in (default: the current folder)"),
                      "include": string("File pattern to include in the search (e.g. \"*.js\", \"*.{ts,tsx}\")")},
                     ["pattern"]))


def _grep_in(arguments: dict, offered: frozenset) -> tuple[str, dict]:
    return "search_code", pruned({"pattern": arguments.get("pattern"), "path": arguments.get("path"),
                                  "glob": arguments.get("include"), "options": f"limit={MATCH_LIMIT}"})


def _grep_out(tool: str, arguments: dict) -> dict:
    return pruned({"pattern": arguments.get("pattern"), "path": arguments.get("path"),
                   "include": arguments.get("glob")})


def _grep_render(tool: str, arguments: dict, output: str) -> str:
    if output.startswith("No results for "):
        return "No files found"
    found = results.match_lines(output)
    if found is None:
        return output
    matches = [match for match in map(results.MATCH_LINE.match, found.lines) if match is not None]
    more = bool(found.more) or len(matches) >= MATCH_LIMIT
    rows, current = [f"Found {len(matches)} matches{' (more matches available)' if more else ''}"], None
    for match in matches:
        if match.group(1) != current:
            if current is not None:
                rows.append("")
            current = match.group(1)
            rows.append(f"{current}:")
        rows.append(f"  Line {match.group(2)}: {match.group(3)}")
    if more:
        rows += ["", "(Results truncated. Consider using a more specific path or pattern.)"]
    return "\n".join(rows)


GLOB = ToolDefinition(
    name="glob",
    description="Finds files whose paths match a glob pattern (e.g. '**/*.js') and gives back their paths.",
    input_schema=obj({"pattern": string("The glob pattern to match files against"),
                      "path": string("The folder to search in; leave it out for the current folder (never write "
                                     "\"undefined\" or \"null\")")}, ["pattern"]))


def _glob_in(arguments: dict, offered: frozenset) -> tuple[str, dict]:
    pattern = arguments.get("pattern")
    if isinstance(pattern, str) and "/" not in pattern and not pattern.startswith("**"):
        pattern = f"**/{pattern}"                     # a bare '*.ts' matches at any depth (ripgrep's glob)
    return "find_files", pruned({"pattern": pattern, "path": arguments.get("path")})


def _glob_out(tool: str, arguments: dict) -> dict:
    return pruned({"pattern": arguments.get("pattern"), "path": arguments.get("path")})


def _glob_render(tool: str, arguments: dict, output: str) -> str:
    if "No file matches '" in output.split("\n")[-1]:
        return "No files found"
    rows = [row for row in output.split("\n") if row.strip()]
    head = next((index for index, row in enumerate(rows) if results.FILES_HEAD.match(row)), None)
    if head is None:
        return output
    root = rows[head].split(" files in ", 1)[1][:-1]
    paths = [posixpath.join(root, row) for row in rows[head + 1:MATCH_LIMIT + head + 1] if not row.startswith("... and ")]
    if len(paths) >= MATCH_LIMIT or "\n... and " in output:
        paths += ["", f"(Results are truncated: showing first {MATCH_LIMIT} results. Consider using a more specific "
                      "path or pattern.)"]
    return "\n".join(paths)


TOOLS = (
    StandardTool(BASH, ("run_shell",), _bash_in, _bash_out, _bash_render, "Run shell commands"),
    StandardTool(READ, ("read_file",), _read_in, _read_out, _read_render, "Read a file or list a folder"),
    StandardTool(GLOB, ("find_files",), _glob_in, _glob_out, _glob_render, "Find files by glob pattern"),
    StandardTool(GREP, ("search_code",), _grep_in, _grep_out, _grep_render, "Search file contents"),
    StandardTool(EDIT, ("edit_file", "multi_edit"), _edit_in, _edit_out,
                 lambda tool, arguments, output: _done("Edit applied successfully.", output),
                 "Replace exact text in a file", ("Read a file before you edit it.",)),
    StandardTool(WRITE, ("write_file",), _write_in, _write_out,
                 lambda tool, arguments, output: _done("Wrote file successfully.", output),
                 "Write a whole file", ("Prefer edit to write for an existing file.",)),
)

OPENCODE = Dialect(
    name="opencode",
    tools=TOOLS,
    preamble=("You work as CarlEgid's interactive coding agent: you help the user with software tasks using the "
              "tools below."),
    rules=("Be short and direct.", "Write file paths out in full when you mention files."),
    vocabulary=(("start_line", "offset"), ("max_lines", "limit"), ("old_text", "oldString"),
                ("new_text", "newString"), ("replace_all", "replaceAll")),
)
