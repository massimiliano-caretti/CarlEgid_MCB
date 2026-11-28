"""The public surface a change touched (functions, flags, settings, routes, exports)."""

from __future__ import annotations

import ast
import json
import re
from dataclasses import dataclass, field
from difflib import get_close_matches


from engine.coding.analysis.ripple.model import CODE_SUFFIXES, JS_SUFFIXES, _suffix, is_test_path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.coding.analysis.ripple.model import FileChange

RENAME_SIMILARITY = 0.8                      # difflib ratio of an added and a removed name read as a rename

# --- extraction patterns ---------------------------------------------------- #
FLAG_CONTEXT = re.compile(r"add_argument|\boption\(|\bOption\(|\.option\(|\bflag\(|addOption|\bargument\(")
FLAG = re.compile(r"""["'](--[a-z0-9][\w-]*)["']""")
SETTINGS_GET = re.compile(r"""\b(?:settings|config|conf|cfg|options|preferences)(?:\.\w+)*(?:\.get\(\s*|\[\s*)["']([A-Za-z_][\w.-]*)["']""")
ENV_VAR = re.compile(r"""(?:os\.environ\.get\(\s*|os\.getenv\(\s*|os\.environ\[\s*|process\.env\[\s*)["']([A-Z][A-Z0-9_]+)["']|process\.env\.([A-Z][A-Z0-9_]+)""")
I18N_CALL = re.compile(r"""(?<![\w$.])(?:_|t|gettext|ngettext|pgettext|gettext_lazy|i18n\.t|\$t|msg|mark|translate)\(\s*(?:[\w.]+\s*,\s*)?("(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*')""")
PY_ROUTE = re.compile(r"""@\w+(?:\.\w+)*\.(get|post|put|delete|patch|route|api_route|websocket)\(\s*[rf]?["']([^"']+)["']""")
JS_ROUTE = re.compile(r"""\b(?:app|router|server|api)\.(get|post|put|delete|patch|all)\(\s*["'`]([^"'`]+)["'`]""")
JS_EXPORT_FUNCTION = re.compile(r"^\s*export\s+(?:default\s+)?(?:async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)\s*\(([^)]*)\)", re.MULTILINE)
JS_EXPORT_ARROW = re.compile(r"^\s*export\s+const\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s+)?(?:function\s*)?\(([^)]*)\)", re.MULTILINE)
JS_IMPORT = re.compile(r"""(?:^\s*import\s+(?:[\w*{}\s,$]+\s+from\s+)?|\brequire\(\s*|\bimport\(\s*)["']([^"'./][^"']*)["']""", re.MULTILINE)


# --------------------------------------------------------------------------- #
# Extraction from one source text
# --------------------------------------------------------------------------- #

@dataclass
class Surface:
    functions: dict[str, tuple[str, str]] = field(default_factory=dict)     # name -> (signature, body fingerprint)
    flags: set[str] = field(default_factory=set)
    settings: dict[str, str] = field(default_factory=dict)                   # key -> group (class or file)
    env: set[str] = field(default_factory=set)
    strings: set[str] = field(default_factory=set)
    routes: set[tuple[str, str]] = field(default_factory=set)
    models: dict[str, set[str]] = field(default_factory=dict)
    imports: dict[str, bool] = field(default_factory=dict)                   # top module -> optional (try/except)


def _python_surface(text: str, rel: str, surface: Surface) -> None:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return
    optional_nodes: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Try) and any(_catches_import_error(h) for h in node.handlers):
            for child in node.body:
                for inner in ast.walk(child):
                    optional_nodes.add(id(inner))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                surface.imports[top] = surface.imports.get(top, True) and id(node) in optional_nodes
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            top = node.module.split(".")[0]
            surface.imports[top] = surface.imports.get(top, True) and id(node) in optional_nodes

    def record(node, prefix: str = "") -> None:
        if node.name.startswith("_"):
            return
        signature = ast.unparse(node.args)
        body = ast.dump(ast.Module(body=node.body, type_ignores=[]))
        surface.functions[prefix + node.name] = (signature, body)

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            record(node)
        elif isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
            bases = {ast.unparse(b).split(".")[-1] for b in node.bases}
            fields = [c.target.id for c in node.body if isinstance(c, ast.AnnAssign) and isinstance(c.target, ast.Name)
                      and not c.target.id.startswith("_")]
            if re.search(r"(Settings|Config|Configuration|Options)$", node.name):
                for name in fields:
                    surface.settings[name] = node.name
            if bases & {"BaseModel", "Schema", "SQLModel", "TypedDict"} or (fields and node.name.endswith(("Model", "Schema"))):
                surface.models[node.name] = set(fields)
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) and not child.name.startswith("_"):
                    record(child, f"{node.name}.")


def _catches_import_error(handler: ast.ExceptHandler) -> bool:
    if handler.type is None:
        return True
    names = {ast.unparse(t) for t in (handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type])}
    return bool(names & {"ImportError", "ModuleNotFoundError", "Exception"})


def _js_surface(text: str, surface: Surface) -> None:
    for pattern in (JS_EXPORT_FUNCTION, JS_EXPORT_ARROW):
        for match in pattern.finditer(text):
            surface.functions[match.group(1)] = (re.sub(r"\s+", " ", match.group(2).strip()), "")
    for match in JS_IMPORT.finditer(text):
        name = match.group(1)
        if name.startswith("node:"):
            continue
        parts = name.split("/")
        top = "/".join(parts[:2]) if name.startswith("@") else parts[0]
        surface.imports[top] = False
    for match in JS_ROUTE.finditer(text):
        surface.routes.add((match.group(1).upper(), match.group(2)))


def extract_surface(text: str | None, rel: str) -> Surface:
    surface = Surface()
    if not text:
        return surface
    suffix = _suffix(rel)
    if suffix == ".py":
        _python_surface(text, rel, surface)
        for match in PY_ROUTE.finditer(text):
            method = match.group(1).upper()
            surface.routes.add(("GET" if method in ("ROUTE", "API_ROUTE") else method, match.group(2)))
    elif suffix in JS_SUFFIXES:
        _js_surface(text, surface)
    for line in text.splitlines():
        if FLAG_CONTEXT.search(line):
            surface.flags.update(FLAG.findall(line))
    for match in SETTINGS_GET.finditer(text):
        surface.settings.setdefault(match.group(1), rel)
    for match in ENV_VAR.finditer(text):
        surface.env.add(match.group(1) or match.group(2))
    for match in I18N_CALL.finditer(text):
        literal = match.group(1)
        try:
            value = json.loads(literal) if literal[0] == '"' else json.loads('"' + literal[1:-1].replace('"', '\\"').replace("\\'", "'") + '"')
        except ValueError:
            continue
        if value.strip():
            surface.strings.add(value)
    return surface


# --------------------------------------------------------------------------- #
# Detectors
# --------------------------------------------------------------------------- #

@dataclass
class TurnSurface:
    added_functions: dict[str, str] = field(default_factory=dict)         # name -> file
    changed_signatures: dict[str, str] = field(default_factory=dict)
    changed_bodies: dict[str, str] = field(default_factory=dict)
    removed_functions: dict[str, str] = field(default_factory=dict)
    moved_functions: set[str] = field(default_factory=set)                # added, but moved or renamed: not new code
    added_flags: dict[str, str] = field(default_factory=dict)
    removed_flags: dict[str, str] = field(default_factory=dict)
    old_flags: dict[str, set[str]] = field(default_factory=dict)          # file -> flags kept
    added_settings: dict[str, str] = field(default_factory=dict)          # key -> group
    removed_settings: dict[str, str] = field(default_factory=dict)
    old_settings: dict[str, set[str]] = field(default_factory=dict)       # group -> keys kept
    added_env: set[str] = field(default_factory=set)
    removed_env: set[str] = field(default_factory=set)
    added_strings: dict[str, str] = field(default_factory=dict)
    added_routes: dict[tuple[str, str], str] = field(default_factory=dict)
    removed_routes: dict[tuple[str, str], str] = field(default_factory=dict)
    old_routes: dict[str, set[tuple[str, str]]] = field(default_factory=dict)
    changed_models: dict[str, str] = field(default_factory=dict)
    added_imports: dict[str, tuple[str, bool]] = field(default_factory=dict)   # module -> (file, optional)
    signature_files: set[str] = field(default_factory=set)                  # code files whose public API changed

    @property
    def public_change(self) -> bool:
        return bool(self.added_functions or self.changed_signatures or self.removed_functions or self.added_flags
                    or self.removed_flags or self.added_settings or self.removed_settings or self.added_routes
                    or self.removed_routes or self.added_env)


def _moved(added: dict[str, str], gone: dict[str, str]) -> set[str]:
    """
    Added names that are an old function under a new place or name (name -> body fingerprint): the same bare name
    (module -> module, function -> method), the same body, or a near-identical name. "No test" is false for these:
    run 2026-10-07, utils.py split into a package, 217 s of fix rounds for `truncate` and `chunked`.
    """
    bare = {_bare(name) for name in gone}
    bodies = {body for body in gone.values() if body}
    return {name for name, body in added.items()
            if _bare(name) in bare or body in bodies or get_close_matches(_bare(name), bare, 1, RENAME_SIMILARITY)}


def turn_surface(changes: list[FileChange]) -> TurnSurface:
    result = TurnSurface()
    added_bodies: dict[str, str] = {}
    gone_bodies: dict[str, str] = {}
    after_all_flags: set[str] = set()
    after_all_functions: set[str] = set()
    after_all_settings: set[str] = set()
    for change in changes:
        if _suffix(change.path) not in CODE_SUFFIXES:
            continue
        before, after = extract_surface(change.before, change.path), extract_surface(change.after, change.path)
        after_all_flags |= after.flags
        after_all_functions |= set(after.functions)
        after_all_settings |= set(after.settings)
        test_file = is_test_path(change.path)
        if not test_file:
            for name, (signature, body) in after.functions.items():
                if name not in before.functions:
                    result.added_functions[name] = change.path
                    added_bodies[name] = body
                    result.signature_files.add(change.path)
                elif before.functions[name][0] != signature:
                    result.changed_signatures[name] = change.path
                    result.signature_files.add(change.path)
                elif body and before.functions[name][1] != body:
                    result.changed_bodies[name] = change.path
            for name in set(before.functions) - set(after.functions):
                result.removed_functions[name] = change.path
                gone_bodies[name] = before.functions[name][1]
                result.signature_files.add(change.path)
            for flag in after.flags - before.flags:
                result.added_flags[flag] = change.path
            for flag in before.flags - after.flags:
                result.removed_flags[flag] = change.path
            if before.flags & after.flags:
                result.old_flags[change.path] = before.flags & after.flags
            for key, group in after.settings.items():
                if key not in before.settings:
                    result.added_settings[key] = group
                else:
                    result.old_settings.setdefault(group, set()).add(key)
            for key, group in before.settings.items():
                if key not in after.settings:
                    result.removed_settings[key] = group
            result.added_env |= after.env - before.env
            result.removed_env |= before.env - after.env
            for value in after.strings - before.strings:
                result.added_strings.setdefault(value, change.path)
            for route in after.routes - before.routes:
                result.added_routes[route] = change.path
            for route in before.routes - after.routes:
                result.removed_routes[route] = change.path
            if before.routes & after.routes:
                result.old_routes[change.path] = before.routes & after.routes
            for model, fields in after.models.items():
                if model in before.models and before.models[model] != fields:
                    result.changed_models[model] = change.path
        for module, optional in after.imports.items():
            if module not in before.imports:
                result.added_imports.setdefault(module, (change.path, optional))
    # A name moved from one changed file to another is not removed
    for name in list(result.removed_functions):
        if name in after_all_functions:
            result.removed_functions.pop(name)
    for flag in list(result.removed_flags):
        if flag in after_all_flags:
            result.removed_flags.pop(flag)
    for key in list(result.removed_settings):
        if key in after_all_settings:
            result.removed_settings.pop(key)
    for name in list(result.added_functions):
        if name in result.removed_functions:
            result.added_functions.pop(name)
    result.moved_functions = _moved(added_bodies, gone_bodies)
    return result


def _bare(name: str) -> str:
    return name.split(".")[-1]
