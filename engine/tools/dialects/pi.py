"""
The pi dialect: the seven built-in tools of the pi coding agent (npm @earendil-works/pi-coding-agent, MIT), for models
fine-tuned inside pi (e.g. a LoRA trained with RL in pi, thinking off).

Interface kept EXACT (what such a model was trained on): the tool names read, bash, edit, write, grep, find, ls; their
parameter names, types and required lists; the shapes of the result texts (plain file text with "Use offset=N to
continue", "(no output)" / "Command exited with code N", "Successfully replaced N block(s) in PATH.", "path:line: text",
"No matches found"...). Descriptions, prompt lines and rules are CarlEgid's own wording of the same facts.

Each tool runs as its CarlEgid tool: read -> read_file, bash -> run_shell, edit -> multi_edit (edit_file when only it is
offered and the call holds one edit), write -> write_file, grep -> search_code, find -> find_files, ls ->
list_directory. pi's default active set is read, bash, edit, write (the "standard only" mode offers just those).
"""

from __future__ import annotations

from engine.tools.dialects import carlegid_results as results
from engine.tools.dialects.base import Dialect, StandardTool
from engine.tools.dialects.translate import (boolean, flag, json_list, literal_pattern, number, obj, option_value,
                                             pruned, seconds_up, string, whole)
from engine.tools.framework.definition import ToolDefinition

MAX_LINES, MAX_KB = 2000, 50


# --------------------------------------------------------------------------- #
# read
# --------------------------------------------------------------------------- #

READ = ToolDefinition(
    name="read",
    description=(f"Reads a file's contents (text files; pictures are attached). A text file is cut at {MAX_LINES} "
                 f"lines or {MAX_KB}KB, whichever comes first: read a large file in parts with offset/limit, and keep "
                 "going with offset until you have all you need."),
    input_schema=obj({"path": string("The file to read (relative or absolute path)"),
                          "offset": number("First line to read, counting from 1"),
                          "limit": number("How many lines to read at most")}, ["path"]))


def _read_in(arguments: dict, offered: frozenset) -> tuple[str, dict]:
    offset = whole(arguments.get("offset"), low=1)
    return "read_file", pruned({"path": arguments.get("path"), "start_line": offset if offset and offset > 1 else None,
                                "max_lines": whole(arguments.get("limit"), low=1)})


def _read_out(tool: str, arguments: dict) -> dict:
    start = whole(arguments.get("start_line"))
    return pruned({"path": arguments.get("path"), "offset": start if start and start > 1 else None,
                   "limit": whole(arguments.get("max_lines"))})


def _read_render(tool: str, arguments: dict, output: str) -> str:
    read = results.numbered_read(output)
    if read is None:
        return output
    text = "\n".join(read.lines)
    if read.end < read.total:
        if arguments.get("max_lines") is not None:
            note = f"[{read.total - read.end} more lines in file. Use offset={read.end + 1} to continue.]"
        else:
            note = f"[Showing lines {read.start}-{read.end} of {read.total}. Use offset={read.end + 1} to continue.]"
        text = f"{text}\n\n{note}"
    return "\n\n".join([text, *read.notes]) if read.notes else text


# --------------------------------------------------------------------------- #
# bash
# --------------------------------------------------------------------------- #

BASH = ToolDefinition(
    name="bash",
    description=(f"Runs a bash command in the current working directory and gives back its stdout and stderr. Only "
                 f"the last {MAX_LINES} lines or {MAX_KB}KB of the output are shown, whichever is smaller. A timeout "
                 "in seconds is optional."),
    input_schema=obj({"command": string("The bash command to run"),
                          "timeout": number("Timeout in seconds (optional; no default)")}, ["command"]))


def _bash_in(arguments: dict, offered: frozenset) -> tuple[str, dict]:
    return "run_shell", pruned({"command": arguments.get("command"),
                                "timeout_s": seconds_up(arguments.get("timeout"), 5, 3600)})


def _bash_out(tool: str, arguments: dict) -> dict:
    return pruned({"command": arguments.get("command"), "timeout": whole(arguments.get("timeout_s"))})


def _bash_render(tool: str, arguments: dict, output: str) -> str:
    shell = results.shell_result(output)
    if shell is None:
        return output
    text = shell.body.rstrip("\n") or "(no output)"
    if shell.notes:
        text = "\n\n".join([text, *shell.notes])
    return text if shell.code == 0 else f"{text}\n\nCommand exited with code {shell.code}"


# --------------------------------------------------------------------------- #
# edit / write
# --------------------------------------------------------------------------- #

EDIT = ToolDefinition(
    name="edit",
    description=("Changes one file by exact text replacement. Each edits[].oldText must match one unique region of "
                 "the original file, and no two may overlap: when two changes touch the same or nearby lines, make "
                 "them one edit. Do not carry long unchanged stretches just to join distant changes."),
    input_schema=obj({
        "path": string("The file to change (relative or absolute path)"),
        "edits": {"type": "array", "description": (
            "One or more targeted replacements, each matched against the original file (not one after the other). "
            "No overlapping or nested edits: changes in the same block or on nearby lines go in one edit."),
            "items": obj({"oldText": string("The exact text of one replacement: unique in the original file and "
                                                 "not overlapping any other edits[].oldText of this call."),
                              "newText": string("The text that replaces it.")}, ["oldText", "newText"])}},
        ["path", "edits"]))


def _edits_of(arguments: dict) -> list:
    edits = json_list(arguments.get("edits"))
    if isinstance(edits, dict):
        edits = [edits]
    edits = list(edits) if isinstance(edits, list) else []
    if isinstance(arguments.get("oldText"), str) and isinstance(arguments.get("newText"), str):
        edits.append({"oldText": arguments["oldText"], "newText": arguments["newText"]})   # the older one-edit form
    return [{"old_text": edit.get("oldText"), "new_text": edit.get("newText")} if isinstance(edit, dict) else edit
            for edit in edits]


def _edit_in(arguments: dict, offered: frozenset) -> tuple[str, dict]:
    edits = _edits_of(arguments)
    if "multi_edit" not in offered and "edit_file" in offered and len(edits) == 1 and isinstance(edits[0], dict):
        return "edit_file", pruned({"path": arguments.get("path"), **edits[0]})
    return "multi_edit", pruned({"path": arguments.get("path"), "edits": edits})


def _edit_out(tool: str, arguments: dict) -> dict:
    edits = arguments.get("edits") if tool == "multi_edit" else [arguments]
    return {"path": arguments.get("path"),
            "edits": [{"oldText": edit.get("old_text"), "newText": edit.get("new_text")}
                      for edit in (edits if isinstance(edits, list) else []) if isinstance(edit, dict)]}


def _with_notes(line: str, notes: str) -> str:
    return f"{line}\n\n{notes}" if notes else line


def _edit_render(tool: str, arguments: dict, output: str) -> str:
    notes = results.write_notes(output)
    if notes is None:
        return output
    count = len(arguments.get("edits") or []) if tool == "multi_edit" else 1
    return _with_notes(f"Successfully replaced {count} block(s) in {arguments.get('path')}.", notes)


WRITE = ToolDefinition(
    name="write",
    description=("Writes content to a file: creates it when it does not exist, replaces it when it does, and makes "
                 "the missing parent folders."),
    input_schema=obj({"path": string("The file to write (relative or absolute path)"),
                          "content": string("What the file will contain")}, ["path", "content"]))


def _write_in(arguments: dict, offered: frozenset) -> tuple[str, dict]:
    return "write_file", pruned({"path": arguments.get("path"), "content": arguments.get("content")})


def _write_out(tool: str, arguments: dict) -> dict:
    return {"path": arguments.get("path"), "content": arguments.get("content")}


def _write_render(tool: str, arguments: dict, output: str) -> str:
    notes = results.write_notes(output)
    return output if notes is None else _with_notes(f"Successfully wrote to {arguments.get('path')}", notes)


# --------------------------------------------------------------------------- #
# grep / find / ls
# --------------------------------------------------------------------------- #

GREP = ToolDefinition(
    name="grep",
    description=("Searches the contents of files for a pattern and gives back the matching lines with their file "
                 "paths and line numbers; .gitignore is respected. At most 100 matches or 50KB are shown, and a long "
                 "line is cut at 500 characters."),
    input_schema=obj({
        "pattern": string("What to search for (a regular expression, or a literal string with literal)"),
        "path": string("Folder or file to search (default: the current folder)"),
        "glob": string("Only the files matching this glob, relative to path, e.g. '*.ts', 'src/**/*.ts' or "
                        "'**/*.spec.ts'; a pattern without '/' matches file names at any depth"),
        "ignoreCase": boolean("Ignore upper and lower case (default: false)"),
        "literal": boolean("Take the pattern as a literal string, not a regular expression (default: false)"),
        "context": number("Lines shown before and after each match (default: 0)"),
        "limit": number("The largest number of matches to show (default: 100)")}, ["pattern"]))
GREP_DEFAULT_LIMIT = 100


def _grep_in(arguments: dict, offered: frozenset) -> tuple[str, dict]:
    pattern = arguments.get("pattern")
    if flag(arguments.get("literal")) and isinstance(pattern, str):
        pattern = literal_pattern(pattern)
    limit = whole(arguments.get("limit"), low=1, high=400) or GREP_DEFAULT_LIMIT
    return "search_code", pruned({"pattern": pattern, "path": arguments.get("path"), "glob": arguments.get("glob"),
                                  "ignore_case": flag(arguments.get("ignoreCase")),
                                  "context_lines": whole(arguments.get("context"), low=0),
                                  "options": f"limit={limit}"})


def _grep_out(tool: str, arguments: dict) -> dict:
    limit = whole(option_value(arguments.get("options"), "limit"))
    return pruned({"pattern": arguments.get("pattern"), "path": arguments.get("path"), "glob": arguments.get("glob"),
                   "ignoreCase": arguments.get("ignore_case"), "context": whole(arguments.get("context_lines")),
                   "limit": limit if limit and limit != GREP_DEFAULT_LIMIT else None})


def _grep_render(tool: str, arguments: dict, output: str) -> str:
    if output.startswith("No results for "):
        return "No matches found"
    found = results.match_lines(output)
    if found is None:
        return output
    lines = []
    for line in found.lines:
        match = results.MATCH_LINE.match(line)
        lines.append(f"{match.group(1)}:{match.group(2)}: {match.group(3)}" if match else line)
    text = "\n".join(lines)
    if found.more:
        shown = len(found.lines)
        text += f"\n\n[{shown} matches limit reached. Use limit={min(shown * 2, 400)} for more, or refine pattern]"
    return text


FIND = ToolDefinition(
    name="find",
    description=("Finds files by glob pattern and gives back their paths relative to the folder searched; "
                 ".gitignore is respected. At most 1000 results or 50KB are shown."),
    input_schema=obj({"pattern": string("Glob pattern of the files, e.g. '*.ts', '**/*.json' or "
                                             "'src/**/*.spec.ts'"),
                          "path": string("Folder to search in (default: the current folder)"),
                          "limit": number("The largest number of results (default: 1000)")}, ["pattern"]))


def _find_in(arguments: dict, offered: frozenset) -> tuple[str, dict]:
    pattern = arguments.get("pattern")
    if isinstance(pattern, str) and "/" not in pattern and not pattern.startswith("**"):
        pattern = f"**/{pattern}"                     # pi: a bare '*.ts' matches at any depth
    return "find_files", pruned({"pattern": pattern, "path": arguments.get("path")})


def _find_out(tool: str, arguments: dict) -> dict:
    return pruned({"pattern": arguments.get("pattern"), "path": arguments.get("path")})


def _find_render(tool: str, arguments: dict, output: str) -> str:
    if "No file matches '" in output.split("\n")[-1]:
        return "No files found matching pattern"
    entries = results.listing(output, results.FILES_HEAD)
    if entries is None:
        return output
    text = "\n".join(entries)
    return f"{text}\n\n[{len(entries)} results limit reached, refine pattern]" if "\n... and " in output else text


LS = ToolDefinition(
    name="ls",
    description=("Lists a folder's contents in alphabetical order, folders with a trailing '/', dotfiles included. "
                 "At most 500 entries or 50KB are shown."),
    input_schema=obj({"path": string("Folder to list (default: the current folder)"),
                          "limit": number("The largest number of entries (default: 500)")}, []))


def _ls_in(arguments: dict, offered: frozenset) -> tuple[str, dict]:
    return "list_directory", {"path": arguments.get("path") or "."}


def _ls_out(tool: str, arguments: dict) -> dict:
    return pruned({"path": arguments.get("path")})


def _entry(row: str) -> str:
    if row.startswith(("DIR   ", "FILE  ")):         # the long form (outside a project): kind, padded name, size, date
        name = row[6:56].rstrip()
        return f"{name}/" if row.startswith("DIR") else name
    return row


def _ls_render(tool: str, arguments: dict, output: str) -> str:
    entries = results.listing(output, results.FOLDER_HEAD)
    if entries is None:
        return output
    names = sorted((_entry(row) for row in entries), key=str.lower)
    if not names:
        return "(empty directory)"
    text = "\n".join(names)
    return f"{text}\n\n[{len(names)} entries limit reached]" if "\n... and " in output else text


# --------------------------------------------------------------------------- #
# The dialect
# --------------------------------------------------------------------------- #

TOOLS = (
    StandardTool(READ, ("read_file",), _read_in, _read_out, _read_render, "Show what a file contains",
                 ("Look at files with read rather than with cat or sed.",)),
    StandardTool(BASH, ("run_shell",), _bash_in, _bash_out, _bash_render,
                 "Run bash commands (ls, grep, find and the like)"),
    StandardTool(EDIT, ("multi_edit", "edit_file"), _edit_in, _edit_out, _edit_render,
                 "Change a file precisely by exact text replacement, several separate changes in one call",
                 ("Use edit for targeted changes, and put all the changes of one file in a single call.",
                  "Each edits[].oldText must match the original file exactly and only once; keep the matches short "
                  "and apart, and merge changes that are close together instead of carrying unchanged text.")),
    StandardTool(WRITE, ("write_file",), _write_in, _write_out, _write_render, "Create a file or replace it whole",
                 ("Use write only for a new file or a complete rewrite.",)),
    StandardTool(GREP, ("search_code",), _grep_in, _grep_out, _grep_render,
                 "Search inside files for a pattern (respects .gitignore)", default=False),
    StandardTool(FIND, ("find_files",), _find_in, _find_out, _find_render,
                 "Find files by glob pattern (respects .gitignore)", default=False),
    StandardTool(LS, ("list_directory",), _ls_in, _ls_out, _ls_render, "List a folder's contents", default=False),
)

PI = Dialect(
    name="pi",
    tools=TOOLS,
    preamble=("You work as the coding assistant of CarlEgid, a coding agent harness: you look into files, run "
              "commands and change code for the user."),
    rules=("Keep your answers short.", "Write file paths out clearly when you work with files."),
    shell_search_rule="Use bash to list, search and find files (ls, rg, find).",
    search_tools=("grep", "find", "ls"),
    shell_tool="bash",
    vocabulary=(("start_line", "offset"), ("max_lines", "limit"), ("old_text", "oldText"), ("new_text", "newText"),
                ("timeout_s", "timeout"), ("ignore_case", "ignoreCase"), ("context_lines", "context")),
    thinking=False,
)
