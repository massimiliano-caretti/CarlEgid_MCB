"""
Godot files checked right after a write (diagnostics.py), so the model reads its errors in the same step.

    script_problems(path)   a GDScript, by Godot itself (--check-only: parse and compile, the script never runs)
    scene_problems(path)    a scene or resource (.tscn, .tres), by its structure only: no program needed
    project_problems(path)  project.godot, by its structure only

Trial 2026-12-31: a project.godot with `window_mode="Windowed"` under made-up sections and no main scene was answered with
no word about it. Godot cannot open such a file, and still ends with exit code 0.

Before this check a script Godot refused with five errors and a "resource" that was neither a scene nor a resource were
both answered with "no errors", and the model built on them.

The script check runs on a copy of the project's scripts, in the sandbox of the play-tests (bubblewrap: no network,
HOME hidden, only the copy writable), without the project's extensions, plugins or assets: half a second. The copy
carries what a script may name from elsewhere: the classes the other scripts declare (class_name, the list Godot
writes when the editor scans the project) and the autoloads. What the copy cannot know is left out of the answer, with
the errors that only follow from it: a file preloaded before it is written, a name from C# or an extension. Without
Godot or the sandbox a script is "not checked", never "no errors".
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import tempfile
from pathlib import Path

logger = logging.getLogger(__name__)

SCRIPT, SCENES = ".gd", (".tscn", ".tres")
MAX_SCRIPTS, MAX_BYTES, MAX_PARENTS = 600, 6 * 1024 * 1024, 8
SKIPPED = {".git", ".hg", ".svn", ".godot", ".import", "node_modules"}
CPU_SECONDS = 20

ERROR = re.compile(r"(?:Parse|Compile) Error: (.+)\n\s+at: .*?\(res://(.+?):(\d+)\)")
CLASS_NAME = re.compile(r"^\s*class_name\s+([A-Za-z_]\w*)(?:\s+extends\s+([\w.]+))?", re.M)
EXTENDS = re.compile(r"^\s*extends\s+([A-Za-z_][\w.]*)", re.M)
SECTION = re.compile(r"^\[(\w+)\]\s*$")
# What the copy cannot tell: a resource not written yet, a name a C# class or an extension may declare
MISSING_FILE = re.compile(r"[Pp]reload file|Could not (?:preload|resolve|find) .*res://")
UNKNOWN_NAME = re.compile(r"not declared in the current scope|Identifier not found|Could not find type|"
                          r"Could not find base class")
FOLLOWS = re.compile(r"Cannot infer the type|Could not (?:resolve|parse|compile)|Failed to compile depended")
ACTION = re.compile(r"\bInput\.(?:is_action_\w+|get_action_\w+|get_axis|get_vector|action_press|action_release)"
                    r"\(([^()\n]*)\)")
QUOTED = re.compile(r"&?\"([^\"\n]+)\"")


def project_root(path: Path) -> Path | None:
    """The folder of the project.godot above the file (None: not written yet)."""
    for folder in list(path.parents)[:MAX_PARENTS]:
        if (folder / "project.godot").is_file():
            return folder
    return None


def available() -> str:
    """The Godot program a script can be checked with ("" = none, or no sandbox to run it in)."""
    from engine.integrations.games.game_sandbox import bubblewrap_usable
    from engine.integrations.games.project_copy import find_godot

    godot = find_godot()
    return godot if godot and bubblewrap_usable() else ""


# --------------------------------------------------------------------------- #
# Scripts
# --------------------------------------------------------------------------- #

def _scripts(root: Path) -> tuple[list[Path], bool] | None:
    """(the project's scripts, whether it has code Godot's script check cannot see); None = too many to copy."""
    found, foreign, size = [], False, 0
    for folder, folders, files in os.walk(root):
        folders[:] = [name for name in folders if name not in SKIPPED and not os.path.islink(os.path.join(folder, name))]
        for name in files:
            path = Path(folder, name)
            foreign = foreign or path.suffix in (".cs", ".gdextension")
            if path.suffix != SCRIPT or path.is_symlink():
                continue
            size += path.stat().st_size
            found.append(path)
            if len(found) > MAX_SCRIPTS or size > MAX_BYTES:
                return None
    return found, foreign


def _section(text: str, name: str) -> list[str]:
    """The `key=value` lines of a section of project.godot."""
    lines, inside = [], False
    for line in text.splitlines():
        header = SECTION.match(line.strip())
        if header:
            inside = header.group(1) == name
        elif inside and "=" in line and not line.lstrip().startswith((";", '"', "{", "}")):
            lines.append(line)
    return lines


def _copy(root: Path, scripts: list[Path], folder: Path) -> None:
    """The scripts, a project.godot with the autoloads only, and the list of the declared classes."""
    classes = []
    for source in scripts:
        relative = source.relative_to(root)
        (folder / relative).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, folder / relative)
        text = source.read_text(encoding="utf-8", errors="replace")
        if declared := CLASS_NAME.search(text):
            base = declared.group(2) or (found.group(1) if (found := EXTENDS.search(text)) else "RefCounted")
            classes.append(f'{{\n"base": &"{base}",\n"class": &"{declared.group(1)}",\n"icon": "",\n"is_abstract": false,'
                           f'\n"is_tool": false,\n"language": &"GDScript",\n"path": "res://{relative.as_posix()}"\n}}')
    settings = root / "project.godot"
    autoloads = _section(settings.read_text(encoding="utf-8", errors="replace"), "autoload") if settings.is_file() else []
    (folder / "project.godot").write_text(
        "\n".join(["config_version=5", "", "[application]", "", 'config/name="check"', "", "[autoload]", "", *autoloads, ""]),
        encoding="utf-8")
    (folder / ".godot").mkdir()
    (folder / ".godot" / "global_script_class_cache.cfg").write_text(f"list=[{', '.join(classes)}]\n", encoding="utf-8")


def read_errors(output: str, relative: str, autoloads: list[str], foreign: bool) -> list[str]:
    """`<line>: <message>` of the file's own errors, without what the copy cannot tell (module docstring)."""
    kept, follows, left_out = [], [], False
    for message, file, line in ERROR.findall(output):
        if file != relative:
            left_out = True                          # another script's error: its own write tells it
            continue
        named = any(re.search(rf"\b{re.escape(name)}\b", message) for name in autoloads)
        if MISSING_FILE.search(message) or (UNKNOWN_NAME.search(message) and (foreign or named)):
            left_out = True
        else:
            (follows if FOLLOWS.search(message) else kept).append(f"{line}: {message.strip()}")
    return list(dict.fromkeys(kept if left_out else [*kept, *follows]))


async def _godot(godot: str, copy: Path, relative: str, run) -> tuple[int, str]:
    from engine.integrations.games.game_sandbox import BASE_PATH, bwrap_prefix, limits_prefix

    program = os.path.realpath(godot)
    home = copy / ".carlegid_home"
    home.mkdir()
    prefix = bwrap_prefix(godot, copy, False)
    return await run([*prefix, "--clearenv", "--setenv", "HOME", str(home), "--setenv", "PATH", BASE_PATH,
                      "--setenv", "LANG", "C.UTF-8", *limits_prefix(CPU_SECONDS), program, "--headless", "--path",
                      str(copy), "--check-only", "--script", f"res://{relative}"], copy)


async def script_problems(path: Path, run) -> list[str] | None:
    """The errors of a GDScript, [] = none, None = not checked. `run(argv, cwd) -> (exit code, output)`."""
    godot = await asyncio.to_thread(available)
    if not godot:
        return None
    project = project_root(path)
    root = project or path.parent
    listed = await asyncio.to_thread(_scripts, root)
    if listed is None:
        return None
    scripts, foreign = listed
    relative = path.relative_to(root).as_posix()
    with tempfile.TemporaryDirectory(prefix="carlegid_godot_") as scratch:
        copy = Path(scratch) / "project"
        copy.mkdir()
        await asyncio.to_thread(_copy, root, scripts, copy)
        code, output = await _godot(godot, copy, relative, run)
    settings = (project / "project.godot").read_text(encoding="utf-8", errors="replace") if project else ""
    autoloads = [line.split("=", 1)[0].strip() for line in _section(settings, "autoload")]
    problems = read_errors(output, relative, autoloads, foreign)
    if code and not ERROR.search(output):
        logger.info("Godot did not check %s (exit %d): %s", path.name, code, output.strip()[-300:])
        return None
    if project:
        problems += await asyncio.to_thread(_undefined_actions, path, scripts, settings)
    return [f"{path.name}:{problem}" for problem in problems]


def _undefined_actions(path: Path, scripts: list[Path], settings: str) -> list[str]:
    """The input actions a script reads that nothing defines: Godot says so only when the game runs."""
    defined = {line.split("=", 1)[0].strip().strip('"') for line in _section(settings, "input")}
    if any("InputMap.add_action" in script.read_text(encoding="utf-8", errors="replace") for script in scripts):
        return []                                    # defined by a script, under a name built there perhaps
    found = []
    for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        for call in ACTION.finditer(line.split("#", 1)[0]):
            for action in QUOTED.findall(call.group(1)):
                if action not in defined and not action.startswith("ui_"):
                    found.append(f'{number}: the input action "{action}" is not defined: add it under [input] in '
                                 f'project.godot, or read the key itself with Input.is_physical_key_pressed(KEY_...)')
    return list(dict.fromkeys(found))


# --------------------------------------------------------------------------- #
# Scenes and resources
# --------------------------------------------------------------------------- #

TAG = re.compile(r"^\[(gd_scene|gd_resource|ext_resource|sub_resource|resource|node|connection|editable)(|\s.*)\]\s*$")
FIELD = re.compile(r"([\w/]+)\s*=\s*(\"(?:[^\"\\]|\\.)*\"|[^\s\"]+(?:\([^)]*\))?)")
USED = re.compile(r"\b(Ext|Sub)Resource\(\s*\"?([^\")\s]+)\"?\s*\)")
NOT_A_CALL = re.compile(r"\b(?:sub_resource|ext_resource)\s*\(")
STRINGS = re.compile(r"\"(?:[^\"\\]|\\.)*\"", re.S)


def _tags(text: str) -> list[tuple[int, str, dict[str, str]]]:
    """(line, name, fields) of the file's [tags], those inside a multi-line string left out."""
    hidden = {number for match in STRINGS.finditer(text) if "\n" in match.group()
              for number in range(text.count("\n", 0, match.start()) + 2, text.count("\n", 0, match.end()) + 2)}
    tags = []
    for number, line in enumerate(text.splitlines(), 1):
        found = TAG.match(line) if number not in hidden else None
        if found:
            tags.append((number, found.group(1), {k: v.strip('"') for k, v in FIELD.findall(found.group(2))}))
    return tags


def scene_problems(path: Path, text: str) -> list[str]:
    """What makes Godot refuse a .tscn / .tres for certain; names, properties and assets are not looked at."""
    tags = _tags(text)
    wanted = "gd_scene" if path.suffix.lower() == ".tscn" else "gd_resource"
    if not tags or tags[0][1] != wanted:
        return [f"{path.name}:1: a {path.suffix} file starts with [{wanted} ... format=3]"]
    problems: list[tuple[int, str]] = []
    if wanted == "gd_resource":
        if tags[0][2].get("type") == "PackedScene" or any(name == "node" for _, name, _ in tags):
            return [f"{path.name}:1: nodes make a scene, not a resource: write a .tscn file starting with "
                    f"[gd_scene format=3]"]
    declared = {"Ext": {f.get("id", "") for _, name, f in tags if name == "ext_resource"},
                "Sub": {f.get("id", "") for _, name, f in tags if name == "sub_resource"}}
    for number, line in enumerate(text.splitlines(), 1):
        for kind, identifier in USED.findall(line):
            if identifier not in declared[kind]:
                problems.append((number, f'{kind}Resource("{identifier}") has no [{kind.lower()}_resource ... '
                                         f'id="{identifier}"] in the file'))
        if NOT_A_CALL.search(STRINGS.sub('""', line)):
            problems.append((number, 'a resource is named with SubResource("id") or ExtResource("id")'))
    problems += _node_problems([(line, fields) for line, name, fields in tags if name == "node"])
    return [f"{path.name}:{number}: {message}" for number, message in sorted(set(problems))]


def _node_problems(nodes: list[tuple[int, dict[str, str]]]) -> list[tuple[int, str]]:
    if not nodes:
        return []
    problems = []
    known, open_paths = {"."}, []                    # open_paths: nodes that bring children of their own scene
    line, root = nodes[0]
    if "parent" in root:
        problems.append((line, "the first node is the scene's root: it has no parent"))
    whole = "instance" in root                       # an inherited scene: its nodes are in the other file
    for line, node in nodes[1:]:
        parent = node.get("parent")
        if parent is None:
            problems.append((line, f'the node "{node.get("name", "?")}" needs a parent: "." is the root, '
                                   f'"A/B" a node under it'))
            continue
        inherited = whole or any(parent == start or parent.startswith(f"{start}/") for start in open_paths)
        if parent not in known and not inherited:
            problems.append((line, f'parent="{parent}" is not a node above: "." is the root, "A/B" a node under it'))
        here = node.get("name", "") if parent == "." else f"{parent}/{node.get('name', '')}"
        known.add(here)
        if "instance" in node or "instance_placeholder" in node:
            open_paths.append(here)
    return problems



# --------------------------------------------------------------------------- #
# project.godot
# --------------------------------------------------------------------------- #

PROJECT = "project.godot"
KEY = re.compile(r"^([\w./\-]+|\"[^\"]+\")\s*=\s*(.*)$")
# What Godot's reader takes as a value: text in quotes, a number, true / false / null, a list, a dictionary, Name(...)
VALUE = re.compile(r"[\"\[{]|[&^@]\"|[-+]?(?:\d|\.\d|inf\b|nan\b)|(?:true|false|null|inf|nan)\b|[A-Za-z_]\w*\s*[(\[]")
NO_MAIN_SCENE = ('no main scene, so Godot cannot run the project: under [application] add '
                 'run/main_scene="res://<scene>.tscn"')


def project_problems(path: Path, text: str) -> list[str]:
    """What makes Godot refuse a project.godot, or run nothing, for certain; unknown settings are not looked at."""
    problems, section, main_scene, depth = [], "", False, 0
    hidden = {number for match in STRINGS.finditer(text) if "\n" in match.group()
              for number in range(text.count("\n", 0, match.start()) + 2, text.count("\n", 0, match.end()) + 2)}
    for number, line in enumerate(text.splitlines(), 1):
        bare = STRINGS.sub('""', line).strip()
        inside, depth = depth > 0 or number in hidden, max(0, depth + sum(map(bare.count, "{[(")) - sum(map(bare.count, "}])")))
        if inside or not bare or bare.startswith(";"):
            continue
        if bare.startswith("[") and bare.endswith("]"):
            section = bare[1:-1].strip()
            continue
        found = KEY.match(line.strip())
        if not found:
            problems.append((number, "not a `key=value` line, a [section] or a ; comment: Godot cannot read the file"))
            continue
        key, value = found.group(1), found.group(2).strip()
        main_scene = main_scene or (section == "application" and key == "run/main_scene" and value not in ("", '""'))
        if not VALUE.match(value):
            problems.append((number, f'the value of {key} must be text in "quotes", a number, true or false: Godot cannot '
                                     f"read the file"))
    if not main_scene:
        problems.append((1, NO_MAIN_SCENE))
    return [f"{path.name}:{number}: {message}" for number, message in sorted(set(problems))]


__all__ = ["PROJECT", "SCENES", "SCRIPT", "available", "project_problems", "project_root", "read_errors", "scene_problems",
           "script_problems"]
