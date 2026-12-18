"""
What Blender code written by the model may do (TODO_LIST OBJ-1), checked on its syntax tree before it ever runs.
Pure standard library: the engine checks a model's answer with it, and object_job.py checks again inside Blender
before running it (the code runs only there, in the task sandbox: network off, only its job folder writable).

The code builds ONE object from meshes and nothing else:

    SIZE = (length, depth, height)       a literal: metres, length along +X (the front), depth Y, height Z
    def build(rng): ...                  makes mesh objects with bpy / bmesh / mathutils; rng is a seeded
                                         random.Random (the same request gives the same object)

check(source) -> [problems]               [] = it may run; every problem names the line
declared_size(source) -> (x, y, z)        SIZE read without running anything (ValueError when it is not a literal)

Refused, whatever the purpose: any import but bpy, bmesh, mathutils, math and random (so never engine.*, os, sys,
subprocess, socket); the builtins that reach files, other code or hidden attributes (open, exec, eval, compile,
__import__, getattr, setattr, globals...); any attribute starting with "_"; the attributes that reach files,
preferences, handlers, add-ons, other scripts or the render (bpy.ops.wm, bpy.app, bpy.utils, bpy.data.texts,
filepath, ...), on whatever name they are reached from. The check is general: it names what the code may touch,
never one object. It is a second wall: the first is the sandbox the code runs in.
"""

from __future__ import annotations

import ast

ALLOWED_IMPORTS = frozenset({"bpy", "bmesh", "mathutils", "math", "random"})
FORBIDDEN_NAMES = frozenset({
    "open", "exec", "eval", "compile", "__import__", "getattr", "setattr", "delattr", "globals", "locals", "vars",
    "input", "breakpoint", "exit", "quit", "help", "memoryview", "__builtins__", "__loader__", "__spec__",
    "classmethod", "staticmethod", "property", "super", "type", "object"})
# attributes that lead out of one object's geometry: files, preferences, handlers, add-ons, scripts, the render
FORBIDDEN_ATTRIBUTES = frozenset({
    "app", "utils", "wm", "script", "preferences", "extensions", "handlers", "timers", "msgbus", "texts",
    "libraries", "filepath", "filepath_raw", "file", "render", "export_scene", "import_scene", "export_mesh",
    "import_mesh", "wm_ops", "as_module", "driver_namespace", "addon_utils", "path", "system", "images", "sounds",
    "fonts", "screens", "window_managers", "workspaces", "text", "sequencer", "image", "sound", "outliner",
    "ed", "anim", "nla", "screen", "console", "info", "node", "cachefile", "buttons", "asset", "paint",
    "sculpt", "gpencil", "grease_pencil", "pose", "armature", "camera", "lights", "cameras", "world", "worlds"})
MAX_CHARS = 24000
MAX_SIZE_M, MIN_SIZE_M = 60.0, 0.01


def _attribute_chain(node: ast.Attribute) -> list[str]:
    names = []
    while isinstance(node, ast.Attribute):
        names.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        names.append(node.id)
    return list(reversed(names))


def _size_node(tree: ast.Module) -> ast.AST | None:
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "SIZE" for t in node.targets):
            return node.value
    return None


def declared_size(source: str) -> tuple[float, float, float]:
    """The SIZE literal (metres) as written; ValueError when missing, not a literal or not three sizes in range."""
    node = _size_node(ast.parse(source))
    if node is None:
        raise ValueError("SIZE = (length, depth, height) is missing")
    try:
        value = ast.literal_eval(node)
    except ValueError as exc:
        raise ValueError("SIZE must be three numbers written out, e.g. SIZE = (0.4, 0.3, 0.9)") from exc
    if not isinstance(value, (tuple, list)) or len(value) != 3 or not all(
            isinstance(v, (int, float)) and not isinstance(v, bool) for v in value):
        raise ValueError("SIZE must be three numbers: (length along X, depth along Y, height along Z) in metres")
    size = tuple(float(v) for v in value)
    if not all(MIN_SIZE_M <= v <= MAX_SIZE_M for v in size):
        raise ValueError(f"SIZE {size} is outside {MIN_SIZE_M:g}-{MAX_SIZE_M:g} m per side")
    return size


def check(source: str) -> list[str]:
    """The problems that keep the code from running ([] = it may run)."""
    if len(source) > MAX_CHARS:
        return [f"the code is {len(source)} characters long, over {MAX_CHARS}"]
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return [f"line {exc.lineno}: syntax error: {exc.msg}"]
    problems: list[str] = []
    for node in ast.walk(tree):
        line = getattr(node, "lineno", 0)
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] not in ALLOWED_IMPORTS:
                    problems.append(f"line {line}: import {alias.name} is not allowed (only "
                                    f"{', '.join(sorted(ALLOWED_IMPORTS))})")
        elif isinstance(node, ast.ImportFrom):
            if node.level or (node.module or "").split(".")[0] not in ALLOWED_IMPORTS:
                problems.append(f"line {line}: from {node.module or '.'} import is not allowed")
            elif any(alias.name == "*" for alias in node.names):
                problems.append(f"line {line}: from {node.module} import * is not allowed")
        elif isinstance(node, ast.Name) and node.id in FORBIDDEN_NAMES:
            problems.append(f"line {line}: {node.id} is not allowed")
        elif isinstance(node, ast.Name) and node.id.startswith("__"):
            problems.append(f"line {line}: {node.id} is not allowed")
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("_"):
                problems.append(f"line {line}: attribute {node.attr} is not allowed")
            elif node.attr in FORBIDDEN_ATTRIBUTES:          # on any name: an alias (o = bpy.ops) is no way round
                problems.append(f"line {line}: {'.'.join(_attribute_chain(node))} is not allowed (only the "
                                f"object's meshes)")
        elif isinstance(node, (ast.Global, ast.Nonlocal, ast.AsyncFunctionDef, ast.Await)):
            problems.append(f"line {line}: {type(node).__name__.lower()} is not allowed")
    if not any(isinstance(n, ast.FunctionDef) and n.name == "build" for n in tree.body):
        problems.append("def build(rng): is missing (it must make the object's meshes)")
    try:
        declared_size(source)
    except ValueError as exc:
        problems.append(str(exc))
    return list(dict.fromkeys(problems))
