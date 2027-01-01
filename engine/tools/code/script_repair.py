"""
Repair of a failed run_python script by edits instead of a rewrite (agent.script_repair_by_edit, on by default).

The logged turns showed that a failed script is usually sent again almost whole: of the retries after a failure,
most were at least 70% identical to the failed script, and writing the same 2,000 tokens again is the slowest part of
a data / script turn on a local model. With the setting on:

  - run_python gets one more optional argument, `edits`: exact {old_text, new_text} replacements applied to the
    chat's LAST script (the newest file run_python saved in the working folder's scripts/, so it survives a restart).
    The fixed script is saved as a new file (the failed one stays) and runs as if its whole code had been sent;
  - the edits are resolved into the full code BEFORE the permission checks (Tool.expand_arguments, called by the
    agent loop when it fits the arguments to the schema): the dialog, the impact analysis and the destructive guard
    see the real script. The call stored in the conversation keeps what the model wrote (prompt cache);
  - a failed run ends with a one-line hint naming the script and the edits path; a failed rewrite that repeats most
    of the previous script says so.

The same setting gives run_python `path`: a .py file already written runs as it is, so it is not typed again (v2: 10 of
67 scripts were near-copies, task 12 sent 1,357 then 1,350 chars). The file's code goes through the same expansion, and
a run that repeated most of the previous script says so.

With the setting off the tool's schema and results are byte-identical to before (no `edits`, no hint).
"""

from __future__ import annotations

import difflib
import re
from pathlib import Path

# Scripts saved by run_python: "<YYYYmmdd_HHMMSS>_<stem>[_N].py" (code_tools.new_script_path)
SCRIPT_NAME = re.compile(r"^(\d{8}_\d{6})_(.+?)(?:_\d+)?\.py$")
NEAR_COPY_RATIO = 0.7                 # a rewrite at least this similar (by lines) to the previous script is a near-copy
NEAR_COPY_MIN_LINES = 15              # short scripts are cheap to resend: never flagged
MAX_EDITS = 30
ERROR_KEY = "_repair_error"           # set by expand(): run() returns this failure (internal, never sent to a model)
SOURCE_KEY = "_repaired_from"         # set by expand(): the script the edits were applied to
PATH_KEY = "_run_path"                # set by expand_call(): the file a path call runs (its folder joins PYTHONPATH)
MAX_SCRIPT_BYTES = 1_000_000

EDITS_PARAMETER = {
    "type": "array",
    "description": "Instead of code: exact replacements in the last script, which then runs again",
    "items": {
        "type": "object",
        "properties": {"old_text": {"type": "string"}, "new_text": {"type": "string"}},
        "required": ["old_text", "new_text"],
    },
}
PATH_PARAMETER = {"type": "string", "description": "Instead of code: a .py file to run as it is"}


def with_edits(parameters: dict) -> dict:
    """The run_python schema with `edits` and `path` (code no longer required: either can replace it)."""
    properties = dict(parameters.get("properties") or {})
    properties.update(edits=EDITS_PARAMETER, path=PATH_PARAMETER)
    return {**parameters, "properties": properties, "required": []}


def last_script(workspace: Path) -> Path | None:
    """The newest script run_python saved in the chat's working folder (None when there is none)."""
    folder = Path(workspace) / "scripts"
    try:
        candidates = [path for path in folder.iterdir() if SCRIPT_NAME.match(path.name) and path.is_file()]
    except OSError:
        return None
    if not candidates:
        return None
    return max(candidates, key=lambda path: (path.stat().st_mtime_ns, path.name))


def script_stem(path: Path) -> str:
    """'20261011_101500_clean_data_2.py' -> 'clean_data' (the new file keeps the descriptive name)."""
    match = SCRIPT_NAME.match(path.name)
    stem = match.group(2) if match else path.stem
    return re.sub(r"^(?:\d{8}_\d{6}_)+", "", stem) or stem       # a name that already held several stamps


def apply_edits(text: str, edits: list) -> str:
    """The script with the edits applied in order (all or none: raises EditError naming the edit that failed)."""
    from engine.tools.files.edit import EditError, Replacement, apply_replacement

    if not isinstance(edits, list) or not edits:
        raise EditError("no edit given (edits)")
    if len(edits) > MAX_EDITS:
        raise EditError(f"too many edits ({len(edits)}, at most {MAX_EDITS}): send the whole code instead")
    for number, edit in enumerate(edits, 1):
        edit = edit if isinstance(edit, dict) else {}
        try:
            text = apply_replacement(text, Replacement(str(edit.get("old_text", "")), str(edit.get("new_text", ""))),
                                     tolerant=True)     # the chat's own scratch script: line-edge spaces tolerated
        except EditError as exc:
            raise EditError(f"edit {number} of {len(edits)}: {exc}") from exc
    return text


def wants_repair(arguments: dict) -> bool:
    """A call that sends edits and no code."""
    return bool(arguments.get("edits")) and not str(arguments.get("code") or "").strip()


def expand(arguments: dict, workspace: Path) -> dict:
    """
    The arguments of a repair call with the full fixed code (a NEW dictionary), or with ERROR_KEY when the edits
    cannot be applied (no earlier script, text not found...). Arguments that are not a repair are returned as they are.
    """
    from engine.tools.files.edit import EditError

    if not wants_repair(arguments):
        return arguments
    source = last_script(workspace)
    if source is None:
        return {**arguments, ERROR_KEY: "there is no earlier script of this chat to fix: send the whole code"}
    try:
        code = apply_edits(source.read_text(encoding="utf-8", errors="replace"), arguments.get("edits"))
    except EditError as exc:
        return {**arguments, ERROR_KEY: f"{exc} (script unchanged: {source.name}; read it with read_file)"}
    except OSError as exc:
        return {**arguments, ERROR_KEY: f"cannot read {source}: {exc.strerror or exc}"}
    expanded = dict(arguments)                       # with its code the call is no longer a repair (wants_repair)
    expanded.update({"code": code, "filename": arguments.get("filename") or f"{script_stem(source)}.py",
                     SOURCE_KEY: source.name})
    return expanded


def script_file(raw: str, context) -> Path:
    """The file a path call names: from the open project (or working folder), then from the working folder."""
    from engine.coding.workspace.paths import resolve_code_path

    found = resolve_code_path(raw, context)
    in_workspace = (Path(context.workspace) / raw).resolve()
    return in_workspace if not found.exists() and in_workspace.exists() else found


def expand_path(arguments: dict, context) -> dict:
    """A path call with the file's code (never a file outside the chat's folders, nor something that is no script)."""
    from engine.coding.workspace.paths import is_freely_writable

    raw = str(arguments.get("path") or "").strip()
    path = script_file(raw, context)
    if not is_freely_writable(path, context):
        return {**arguments, ERROR_KEY: f"{raw} is outside the open project and the working folder"}
    if path.suffix != ".py" or not path.is_file():
        return {**arguments, ERROR_KEY: f"no Python file at {raw}"}
    try:
        if path.stat().st_size > MAX_SCRIPT_BYTES:
            return {**arguments, ERROR_KEY: f"{raw} is too large to run as a script"}
        code = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return {**arguments, ERROR_KEY: f"cannot read {raw}: {exc.strerror or exc}"}
    return {**arguments, "code": code, "filename": arguments.get("filename") or path.name, PATH_KEY: str(path)}


def expand_call(arguments: dict, context) -> dict:
    """The arguments of a call that sends a path or edits instead of code, with the full code."""
    if str(arguments.get("path") or "").strip() and not str(arguments.get("code") or "").strip():
        return expand_path(arguments, context)
    return expand(arguments, context.workspace)


def near_copy(previous: str, code: str) -> bool:
    """True when `code` repeats most of `previous` (compared by lines: fast on long scripts)."""
    old, new = previous.splitlines(), code.splitlines()
    if min(len(old), len(new)) < NEAR_COPY_MIN_LINES:
        return False
    matcher = difflib.SequenceMatcher(None, old, new, autojunk=False)
    return matcher.quick_ratio() >= NEAR_COPY_RATIO and matcher.ratio() >= NEAR_COPY_RATIO


REPEAT_HINT = ("\nThis script repeated most of the previous one. Next time send only the change "
               "(run_python(edits=...)) or run a saved file (run_python(path=...)).")


def failure_hint(script: Path, repeated: bool) -> str:
    """The line appended to a failed run (the model fixes the script with edits, not with a rewrite)."""
    lead = "This script repeated most of the previous one. " if repeated else ""
    return (f"\n{lead}To fix it, send only the change: run_python(edits=[{{\"old_text\": \"...\", \"new_text\": \"...\"}}]) "
            f"applies exact replacements to {script.name} and runs it again (do not rewrite the whole script).")
