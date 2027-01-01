"""
Split one large module into a package of modules by responsibility, mechanically and without behaviour change.

    python scripts/dev/restructure/split_module.py audit NAME        # can NAME (splits.py) be split mechanically?
    python scripts/dev/restructure/split_module.py split NAME        # do it (git mv + new files), then verify
    python scripts/dev/restructure/split_module.py audit-large       # patch audit of every module over 1000 lines

What `split` does with a spec of splits.py (module, parts = {part: [top-level names]}, rest = the part of the
names nobody listed):
  1. every top-level statement goes to its part, with the comments and blank lines above it; the module's
     imports are copied into every part and pruned with ruff (F401 --fix); `from __future__` is kept;
  2. a part that needs names of another part imports them (runtime references at module level; names used only in
     annotations under `if TYPE_CHECKING:`); a part that calls globals() / vars() imports every name of the module
     (it looks names up dynamically); the runtime import graph must be acyclic, else the split stops;
  3. the old module becomes the package's __init__.py (git mv, so history follows): its docstring, then explicit
     re-exports of EVERY top-level name (public and private), so every `from <module> import x` keeps working;
  4. `Path(__file__)` anchors of the moved statements are recomputed (restructure.py), patch-target strings
     "<module>.<name>" in tests and engine are repointed to the defining part;
  5. checks: every definition of the old module exists in exactly one part with the same AST size; ruff F821
     (undefined names) is clean on the parts.

The audit refuses a split when a test patches a name THROUGH THE MODULE OBJECT (`monkeypatch.setattr(mod, "x")`,
`mod.x = fake`) and the module's own code uses that name: after the split the patch would land on the facade and
the code would no longer see it. Such a split is not mechanical: its patch sites must be repointed by hand first
(SPLITS.md lists them).
"""

from __future__ import annotations

import argparse
import ast
import keyword
import re
import subprocess
import sys
import textwrap
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import restructure  # noqa: E402
import splits  # noqa: E402

PYTHON = restructure.os.environ.get("CARLEGID_PY", str(Path.home() / "miniforge3/envs/chatbot_llm/bin/python"))
SEARCH_ROOTS = ("engine", "tests", "scripts", "integrations")


@dataclass
class Statement:
    node: ast.stmt
    text: str
    names: tuple[str, ...]
    first_line: int = 1                       # 1-based line of the first line of `text` in the module


def _defined_names(node: ast.stmt) -> tuple[str, ...]:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return (node.name,)
    if isinstance(node, ast.Assign):
        names = []
        for target in node.targets:
            elements = target.elts if isinstance(target, (ast.Tuple, ast.List)) else [target]
            names += [element.id for element in elements if isinstance(element, ast.Name)]
        return tuple(names)
    if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
        return (node.target.id,)
    return ()


def statements(source: str) -> tuple[str | None, list[Statement]]:
    """(module docstring, top-level statements with the comments / blank lines above each)."""
    tree = ast.parse(source)
    lines = restructure._lines(source)
    result, cursor, docstring = [], 0, None
    body = tree.body
    if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant) and \
            isinstance(body[0].value.value, str):
        docstring = "".join(lines[: body[0].end_lineno])
        cursor = body[0].end_lineno
        body = body[1:]
    for node in body:
        text = "".join(lines[cursor: node.end_lineno])
        result.append(Statement(node, text, _defined_names(node), cursor + 1))
        cursor = node.end_lineno
    return docstring, result


def _is_import(node: ast.stmt) -> bool:
    """Imports, `if TYPE_CHECKING:` import blocks and `try: import x / except ImportError` blocks."""
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        return True
    if isinstance(node, ast.If) and "TYPE_CHECKING" in ast.unparse(node.test):
        return all(isinstance(child, (ast.Import, ast.ImportFrom)) for child in node.body)
    if isinstance(node, ast.Try):
        return all(isinstance(child, (ast.Import, ast.ImportFrom)) for child in node.body)
    return False


def _loads(node: ast.AST, future_annotations: bool) -> tuple[set[str], set[str]]:
    """(names read at run time, names read only in annotations) by a top-level statement."""
    runtime, annotation = set(), set()

    def visit(item: ast.AST, in_annotation: bool) -> None:
        if isinstance(item, ast.Name) and isinstance(item.ctx, ast.Load):
            (annotation if in_annotation else runtime).add(item.id)
        if isinstance(item, ast.Constant) and isinstance(item.value, str) and (
                in_annotation or re.fullmatch(r"[A-Za-z_][\w.]*(\s*\|\s*[A-Za-z_][\w.]*)*", item.value)):
            # a quoted annotation ("ResourceLimits | None") or a forward reference in a type alias
            # (Callable[["Localization"], ...]): the names are needed for type checking only
            try:                                       # a quoted annotation: "ResourceLimits | None"
                quoted = ast.parse(item.value, mode="eval")
            except SyntaxError:
                quoted = None
            if quoted is not None:
                annotation.update(n.id for n in ast.walk(quoted) if isinstance(n, ast.Name))
        for field_name, value in ast.iter_fields(item):
            children = value if isinstance(value, list) else [value]
            for child in children:
                if isinstance(child, ast.AST):
                    annotated = in_annotation or (future_annotations and field_name in ("annotation", "returns"))
                    visit(child, annotated)

    visit(node, False)
    return runtime, annotation - runtime


def _dynamic(node: ast.AST) -> bool:
    return any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in ("globals", "vars", "eval")
               for n in ast.walk(node))


def _module_name(path: str) -> str:
    return restructure._dotted(path)


# ---------------------------------------------------------------------------------------------------------------
# patch audit

def patch_sites(module: str, names: set[str]) -> list[tuple]:
    """(file, line, kind, name, alias node): "string" = a "<module>.<name>" target, "object" = patched through the
    module object (setattr(alias, "name") / alias.name = ...), with the alias Name node to repoint."""
    sites = []
    dotted = re.compile(re.escape(module) + r"\.([A-Za-z_]\w*)")
    files = subprocess.run(["git", "ls-files", *SEARCH_ROOTS], capture_output=True, text=True).stdout.split()
    for path in files:
        if not path.endswith(".py"):
            continue
        try:
            source = Path(path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if module not in source and module.rsplit(".", 1)[-1] not in source:
            continue
        try:
            tree = ast.parse(source)
        except SyntaxError:
            continue
        aliases = set()
        parent, _, leaf = module.rpartition(".")
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == parent:
                aliases |= {a.asname or a.name for a in node.names if a.name == leaf}
            elif isinstance(node, ast.Import):
                aliases |= {a.asname for a in node.names if a.name == module and a.asname}
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                for match in dotted.finditer(node.value):
                    if match.group(1) in names and node.value.startswith(module):
                        sites.append((path, node.lineno, "string", match.group(1), None))
            if isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(node.func, "id", "")) in (
                    "setattr", "delattr", "object") \
                    and len(node.args) >= 2 and isinstance(node.args[0], ast.Name) and node.args[0].id in aliases \
                    and isinstance(node.args[1], ast.Constant) and node.args[1].value in names:
                sites.append((path, node.lineno, "object", node.args[1].value, node.args[0]))
            if isinstance(node, (ast.Assign, ast.AugAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) and \
                            target.value.id in aliases and target.attr in names:
                        sites.append((path, node.lineno, "object", target.attr, target.value))
    return sites


def audit(spec: splits.Split, quiet: bool = False) -> tuple[bool, dict]:
    """Patch sites of the module's names. A patched name stays ONE module global after the split: the tests are
    repointed to the defining part, and the other parts that read it read it through that part's module object
    (`_common.name`) instead of importing a copy. Blocked only when a reading part also binds the name locally."""
    source = Path(spec.module).read_text(encoding="utf-8")
    _, items = statements(source)
    module = _module_name(spec.module)
    defined = {name for item in items for name in item.names}
    imported = {alias.asname or alias.name.split(".")[0] for item in items if _is_import(item.node)
                for node in ast.walk(item.node) if isinstance(node, (ast.Import, ast.ImportFrom))
                for alias in node.names if alias.name != "*"}
    imported -= defined
    owner = _owners(spec, items)
    future = "from __future__ import annotations" in source
    uses: dict[str, set[str]] = {}                         # name -> parts that read it
    bound: dict[str, set[str]] = {}                        # name -> parts that bind it locally (args, assignments)
    for item in items:
        runtime, annotation = _loads(item.node, future)
        part = _part_of(item, owner, spec)
        for name in (runtime | annotation) & (defined | imported):
            uses.setdefault(name, set()).add(part)
        for node in ast.walk(item.node):
            local = node.arg if isinstance(node, ast.arg) else (
                node.id if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load) else None)
            if local in defined and local not in item.names:
                bound.setdefault(local, set()).add(part)
    globals_blocking = []
    for item in items:
        part = _part_of(item, owner, spec)
        for node in ast.walk(item.node):
            if isinstance(node, ast.Global):
                for name in node.names:
                    if name in defined and owner.get(name, spec.rest) != part:
                        globals_blocking.append(f"`global {name}` in part {part}, defined in part "
                                                f"{owner.get(name, spec.rest)}: keep them together")
    # names the module only imports can be patched through it too (`monkeypatch.setattr(mod, "open_session")`):
    # their home is the first part that reads them (it keeps its import), the other parts read them from there
    sites = [site for site in patch_sites(module, defined | imported)
             if site[3] in defined or uses.get(site[3], set()) - {"*imports*"}]
    patched = sorted({site[3] for site in sites})
    homes = {}
    qualified = {}
    blocking = list(globals_blocking)
    for name in patched:
        home = owner.get(name, spec.rest) if name in defined else sorted(uses[name] - {"*imports*"})[0]
        homes[name] = home
        others = uses.get(name, set()) - {home, "*imports*"}
        clash = others & bound.get(name, set())
        if clash:
            blocking.append(f"{name}: patched, read by {sorted(others)} where it is also a local name {sorted(clash)}")
        if others:
            qualified[name] = (home, others)
    if not quiet:
        for line in blocking:
            print("BLOCKING", line)
        objects = sum(1 for site in sites if site[2] == "object")
        print(f"audit {spec.module}: {len(sites)} patch site(s) ({objects} through the module object) on "
              f"{len(patched)} name(s), {len(qualified)} read across parts (qualified access), "
              f"{len(blocking)} blocking")
    return not blocking, {"sites": sites, "uses": uses, "owner": owner, "qualified": qualified, "patched": patched,
                          "homes": homes}


def _owners(spec: splits.Split, items: list[Statement]) -> dict[str, str]:
    owner = {}
    for part, names in spec.parts.items():
        for name in names:
            owner[name] = part
    unknown = set(owner) - {name for item in items for name in item.names}
    if unknown:
        raise SystemExit(f"{spec.module}: names in the spec that the module does not define: {sorted(unknown)}")
    return owner


def _part_of(item: Statement, owner: dict[str, str], spec: splits.Split) -> str:
    if _is_import(item.node):
        return "*imports*"
    parts = {owner.get(name, spec.rest) for name in item.names} or {spec.rest}
    if len(parts) > 1:
        raise SystemExit(f"{spec.module}:{item.node.lineno}: one statement defines names of two parts {parts}")
    return parts.pop()


# ---------------------------------------------------------------------------------------------------------------
# split

def split(spec: splits.Split) -> int:
    ok, facts = audit(spec)
    if not ok:
        print("not mechanical: repoint the blocking patch sites first (see SPLITS.md)")
        return 1
    source = Path(spec.module).read_text(encoding="utf-8")
    docstring, items = statements(source)
    clashes = sorted(({spec.rest} | set(spec.parts)) & {name for item in items for name in item.names})
    if clashes:   # the package re-exports the name: `<package>.<part>` would be it, not the module (2026-10-26)
        print(f"a part is named like a name of the module: {', '.join(clashes)}; rename the part")
        return 1
    module = _module_name(spec.module)
    owner = facts["owner"]
    future = "from __future__ import annotations" in source
    package_dir = Path(spec.module[:-3])
    imports = [item for item in items if _is_import(item.node)
               and not (isinstance(item.node, ast.ImportFrom) and item.node.module == "__future__")]
    by_part: dict[str, list[Statement]] = {part: [] for part in [*spec.parts, spec.rest]}
    for item in items:
        part = _part_of(item, owner, spec)
        if part != "*imports*":
            by_part[part].append(item)
    defined_in = {name: part for part, chunk in by_part.items() for item in chunk for name in item.names}
    needs: dict[str, tuple[set[str], set[str]]] = {}
    modules_needed: dict[str, list[str]] = {}
    for part, chunk in by_part.items():
        runtime, annotation = set(), set()
        dynamic = any(_dynamic(item.node) for item in chunk)
        for item in chunk:
            r, a = _loads(item.node, future)
            runtime |= r
            annotation |= a
        if dynamic:
            runtime |= set(defined_in)
        own = {name for item in chunk for name in item.names}
        via_module = {n for n, (home, others) in facts["qualified"].items() if part in others}
        needs[part] = ({n for n in runtime if n in defined_in and n not in own and n not in via_module},
                       {n for n in annotation - runtime if n in defined_in and n not in own and n not in via_module})
        modules_needed[part] = sorted({facts["qualified"][n][0] for n in via_module})
    graph_needs = {part: (needs[part][0] | {f"<module {m}>" for m in modules_needed[part]}, needs[part][1])
                   for part in needs}
    order = _acyclic(graph_needs, {**defined_in, **{f"<module {m}>": m for m in by_part}})
    if order is None:
        print("the parts import each other at run time (a cycle): change the spec. Part -> part (names):")
        for part, (runtime, _) in sorted(needs.items()):
            targets: dict[str, list[str]] = {}
            for name in runtime:
                targets.setdefault(defined_in[name], []).append(name)
            for other in modules_needed[part]:
                targets.setdefault(other, []).append("<patched names>")
            for other, names in sorted(targets.items()):
                print(f"  {part} -> {other}: {', '.join(sorted(names)[:8])}")
        return 1
    # 1. the old module becomes the package marker (history follows the file)
    package_dir.mkdir(exist_ok=True)
    init = package_dir / "__init__.py"
    subprocess.run(["git", "mv", spec.module, str(init)], check=True)
    for part, chunk in by_part.items():
        runtime, annotation = needs[part]
        doc = textwrap.fill(spec.docs.get(part, part), 116)
        lines = [f'"""{doc}"""\n\n' if "\n" not in doc else f'"""\n{doc}\n"""\n\n']
        if future:
            lines.append("from __future__ import annotations\n\n")
        lines += [item.text.lstrip("\n") if index == 0 else item.text for index, item in enumerate(imports)]
        lines.append("\n")
        for other in order:
            names = sorted(n for n in runtime if defined_in[n] == other)
            if names:
                lines.append(_import_line(f"{module}.{other}", names))
            if other in modules_needed[part]:
                lines.append(f"from {module} import {other} as _{other}_module   # patched names: read at call time\n")
        type_only = sorted(annotation)
        if type_only:
            lines.append("from typing import TYPE_CHECKING\n\nif TYPE_CHECKING:\n")
            for other in order:
                names = sorted(n for n in type_only if defined_in[n] == other)
                if names:
                    lines.append(_import_line(f"{module}.{other}", names, "    "))
        body = "".join(_qualify(item, facts["qualified"], part) for item in chunk)
        # the loggers keep the old module's name (log filters, caplog in tests, the logging configuration)
        body = re.sub(r"\bgetLogger\(__name__\)", f'getLogger("{module}")', body)
        lines.append(body if body.startswith("\n") else "\n\n" + body)
        target = package_dir / f"{part}.py"
        text = "".join(lines)
        report = restructure.Report()
        model = restructure.Model(files={}, removed=set())
        edits = restructure._anchor_edits(text, spec.module, str(target), model, report)
        target.write_text(restructure._apply(text, edits), encoding="utf-8")
    note = textwrap.fill(f"Split by responsibility into: {', '.join(order)}. Every name of the old module stays "
                         "importable from here: its imports, then its definitions (re-exports).", 116,
                         initial_indent="# ", subsequent_indent="# ")
    facade = [docstring or f'"""{module}"""\n', "# ruff: noqa: F401\n", "\n", note + "\n"]
    if future:
        facade.insert(2, "\nfrom __future__ import annotations\n")
    facade += [item.text.lstrip("\n") if index == 0 else item.text for index, item in enumerate(imports)]
    facade.append("\n")
    dynamic = {name: facts["homes"][name] for name in facts["patched"]}
    imported_patched = sorted(name for name in dynamic if name not in defined_in)
    if imported_patched:                # served by __getattr__ from their home part, like the other patched names
        facade.append(f"del {', '.join(imported_patched)}\n")
    for part in order:
        names = sorted({n for item in by_part[part] for n in item.names} - set(dynamic))
        if names:
            facade.append(f"from {module}.{part} import (\n" + "".join(f"    {name},\n" for name in names) + ")\n")
    if dynamic:
        facade.append(_DYNAMIC_TEMPLATE.format(table="".join(f'    "{name}": "{part}",\n'
                                                             for name, part in sorted(dynamic.items()))))
    init.write_text("".join(facade), encoding="utf-8")
    part_files = [str(package_dir / f"{part}.py") for part in by_part]
    subprocess.run([PYTHON, "-m", "ruff", "check", "--select", "F401", "--fix", "-q", *part_files],
                   capture_output=True)
    problems = subprocess.run([PYTHON, "-m", "ruff", "check", "--select", "F821,F811,F401", *part_files, str(init)],
                              capture_output=True, text=True)
    if problems.returncode:
        print(problems.stdout[-3000:])
        _rollback(spec.module, package_dir, part_files)
        return 1
    if _same_definitions(re.sub(r"\bgetLogger\(__name__\)", f'getLogger("{module}")', source), part_files):
        _rollback(spec.module, package_dir, part_files)
        return 1
    _repoint(facts["sites"], module, facts["homes"])
    subprocess.run(["git", "add", str(package_dir)], check=True)
    if Path("tests/test_structure.py").exists():          # the ratchet: the split file leaves the allow-list
        _carry_allowlist(spec.module, part_files)
        subprocess.run([PYTHON, "tests/test_structure.py", "--shrink"], check=True)
    return 0


def _carry_allowlist(module_path: str, part_files: list[str], limit: int = 600) -> None:
    """A part still over the line limit (one big class) takes over the old file's allow-list entry, with its own
    smaller length: the list still only shrinks, and the part is the next thing to split (SPLITS.md)."""
    import json
    allowlist = Path("tests/support/structure_allowlist.json")
    if not allowlist.exists():
        return
    data = json.loads(allowlist.read_text(encoding="utf-8"))
    if module_path not in data.get("files", {}):
        return
    for path in part_files:
        lines = Path(path).read_text(encoding="utf-8").count("\n")
        if lines > limit:
            data["files"][path] = lines
            print(f"allow-list: {path} ({lines} lines) takes over the entry of {module_path}")
    allowlist.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")


_DYNAMIC_TEMPLATE = '''

# Names that tests patch: they live in ONE module (the one that defines them) and are always read from it, so a
# patch of that module is seen by every reader, here included (`from <this package> import name` reads it at call
# time through __getattr__).
_PATCHED = {{
{table}}}


def __getattr__(name):
    if name in _PATCHED:
        import importlib
        return getattr(importlib.import_module(f"{{__name__}}.{{_PATCHED[name]}}"), name)
    raise AttributeError(f"module {{__name__!r}} has no attribute {{name!r}}")


def __dir__():
    return sorted(set(globals()) | set(_PATCHED))
'''


def _rollback(module_path: str, package_dir: Path, part_files: list[str]) -> None:
    """Undo a split that failed its checks: the generated parts go, the module file comes back."""
    for path in part_files:
        Path(path).unlink(missing_ok=True)
    subprocess.run(["git", "mv", str(package_dir / "__init__.py"), module_path], check=True)
    subprocess.run(["git", "checkout", "--", module_path], check=True)
    cache = package_dir / "__pycache__"
    if cache.is_dir():
        for item in cache.glob("*.pyc"):
            item.unlink()
        cache.rmdir()
    package_dir.rmdir()
    print(f"rolled back: {module_path} unchanged")


def _qualify(item: Statement, qualified: dict[str, tuple[str, set[str]]], part: str) -> str:
    """The statement's text with every read of a patched name of another part written `_<part>_module.name`."""
    edits = []
    for node in ast.walk(item.node):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id in qualified and \
                part in qualified[node.id][1]:
            edits.append((node.lineno - item.first_line, node.col_offset, node.end_col_offset,
                          f"_{qualified[node.id][0]}_module.{node.id}"))
    if not edits:
        return item.text
    lines = item.text.split("\n")
    for row, start, end, text in sorted(edits, reverse=True):
        raw = lines[row].encode("utf-8")
        lines[row] = (raw[:start] + text.encode("utf-8") + raw[end:]).decode("utf-8")
    return "\n".join(lines)


def _repoint(sites: list[tuple], module: str, defined_in: dict[str, str]) -> None:
    """Patch targets follow their name: "<module>.<name>" -> "<module>.<part>.<name>"; setattr(alias, "name") and
    alias.name = ... -> alias.<part>."""
    by_file: dict[str, list[tuple]] = {}
    for site in sites:
        by_file.setdefault(site[0], []).append(site)
    for path, items in by_file.items():
        text = Path(path).read_text(encoding="utf-8")
        lines = text.split("\n")
        for _, _, kind, name, alias in sorted(items, key=lambda s: (s[4].lineno, s[4].col_offset) if s[4] else (0, 0),
                                              reverse=True):
            if kind == "object":
                row = alias.lineno - 1
                raw = lines[row].encode("utf-8")
                lines[row] = (raw[:alias.end_col_offset] + f".{defined_in[name]}".encode("utf-8")
                              + raw[alias.end_col_offset:]).decode("utf-8")
        text = "\n".join(lines)
        for _, _, kind, name, _ in items:
            if kind == "string":
                text = re.sub(re.escape(f"{module}.{name}") + r"\b", f"{module}.{defined_in[name]}.{name}", text)
        Path(path).write_text(text, encoding="utf-8")


def _import_line(module: str, names: list[str], indent: str = "") -> str:
    line = f"{indent}from {module} import {', '.join(names)}"
    if len(line) <= 120:
        return line + "\n"
    return f"{indent}from {module} import (\n" + "".join(f"{indent}    {name},\n" for name in names) + f"{indent})\n"


def _acyclic(needs: dict[str, tuple[set[str], set[str]]], defined_in: dict[str, str]) -> list[str] | None:
    graph = {part: {defined_in[n] for n in runtime} for part, (runtime, _) in needs.items()}
    order, done, visiting = [], set(), set()

    def visit(part: str) -> bool:
        if part in done:
            return True
        if part in visiting:
            return False
        visiting.add(part)
        if not all(visit(dep) for dep in sorted(graph[part])):
            return False
        visiting.discard(part)
        done.add(part)
        order.append(part)
        return True

    return order if all(visit(part) for part in sorted(graph)) else None


class _Unqualify(ast.NodeTransformer):
    """`_part_module.name` (written by _qualify) back to `name`, for the definition comparison."""

    def visit_Attribute(self, node: ast.Attribute) -> ast.AST:
        if isinstance(node.value, ast.Name) and re.fullmatch(r"_\w+_module", node.value.id):
            return ast.copy_location(ast.Name(id=node.attr, ctx=node.ctx), node)
        return self.generic_visit(node)


def _same_definitions(source: str, part_files: list[str]) -> int:
    import verify
    before = verify._definitions(source)
    after: dict[str, int] = {}
    for path in part_files:
        tree = _Unqualify().visit(ast.parse(Path(path).read_text(encoding="utf-8")))
        for name, size in verify._definitions(ast.unparse(tree)).items():
            if name in after:
                print(f"DEFINED TWICE {name}")
                return 1
            after[name] = size
    lost = sorted(set(before) - set(after))
    changed = sorted(name for name in before if name in after and before[name] != after[name])
    for name in lost:
        print("LOST", name)
    for name in changed:
        print("CHANGED", name)
    print(f"split: {len(before)} definitions, {len(lost)} lost, {len(changed)} changed")
    return 1 if lost or changed else 0


def tools_spec(module_path: str) -> splits.Split:
    """The spec of a tools module: one module per Tool class (with the constants and helpers only it uses),
    `catalog` for the names that list the tool classes (AGENT_TOOLS...), `common` for every shared helper."""
    source = Path(module_path).read_text(encoding="utf-8")
    _, items = statements(source)
    future = "from __future__ import annotations" in source
    tools = [item.node for item in items if isinstance(item.node, ast.ClassDef) and not item.node.name.startswith("_")
             and item.node.name.endswith("Tool") and any(
                 isinstance(s, ast.Assign) and any(getattr(t, "id", "") == "name" for t in s.targets)
                 for s in item.node.body)]
    tool_names = [node.name for node in tools]
    prefix = _common_prefix([name[:-4] for name in tool_names])
    part_of = {name: _snake(name[len(prefix):-4]) or _snake(name[:-4]) for name in tool_names}
    reads: dict[str, set[str]] = {}                    # top-level name -> names its statement reads
    defined = {name for item in items for name in item.names}
    for item in items:
        runtime, annotation = _loads(item.node, future)
        for name in item.names:
            reads[name] = (runtime | annotation) & defined
    readers: dict[str, set[str]] = {name: set() for name in defined}
    for name, used in reads.items():
        for other in used:
            readers[other].add(name)
    owner = dict(part_of)
    for name in defined - set(owner):                 # names that list tool classes
        listed = reads.get(name, set()) & set(tool_names)
        if len(listed) == 1 and readers[name] & listed:  # one tool's own attribute (Tool.operations = ...)
            owner[name] = part_of[listed.pop()]
        elif listed:
            owner[name] = "catalog"
    changed = True
    while changed:                                     # helpers used by exactly one tool's part go with it
        changed = False
        for name in sorted(defined - set(owner)):
            parts = {owner.get(user) for user in readers[name]}
            if len(parts) == 1 and None not in parts and parts != {"catalog"}:
                owner[name] = parts.pop()
                changed = True
    parts: dict[str, list[str]] = {}
    for name, part in owner.items():
        parts.setdefault(part, []).append(name)
    docs = {part_of[name]: f"The {name} tool." for name in tool_names}
    docs.update(catalog="The lists of the tools (registration).", common="Helpers shared by the tools.")
    return splits.Split(module=module_path, parts=parts, rest="common", docs=docs)


def _common_prefix(names: list[str]) -> str:
    if len(names) < 2:
        return ""
    prefix = names[0]
    for name in names[1:]:
        while not name.startswith(prefix):
            prefix = prefix[:-1]
    # keep whole CamelCase words only
    while prefix and len(prefix) < len(names[0]) and not names[0][len(prefix)].isupper():
        prefix = prefix[:-1]
    return prefix


def _snake(name: str) -> str:
    snake = re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()
    return f"{snake}_tool" if keyword.iskeyword(snake) or snake in ("catalog", "common") else snake


def split_all(trailer: str) -> int:
    """Every split of splits.py (SPLITS, then TOOL_SPLITS) that is not done yet, one commit each; stops at the
    first one that fails (it is rolled back: fix the spec or the blocking sites, then run again)."""
    jobs = [(name, spec) for name, spec in splits.SPLITS.items()]
    jobs += [(path, None) for path in splits.TOOL_SPLITS]
    if subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], capture_output=True,
                      text=True).stdout.strip():
        print("the work tree has changes: commit them first (each split is its own commit)")
        return 1
    for name, spec in jobs:
        module_path = spec.module if spec else name
        if not Path(module_path).exists():
            print(f"done already: {module_path}")
            continue
        spec = spec or tools_spec(name)
        print(f"== {spec.module}", flush=True)
        if split(spec):
            return 1
        subprocess.run(["git", "add", "-A", "engine", "tests"], check=True)
        subprocess.run(["git", "add", "-u"], check=True)
        message = f"Structure (I205): split {spec.module} by responsibility (scripted: split_module.py)"
        subprocess.run(["git", "commit", "-q", "-m", message + (f"\n\n{trailer}" if trailer else "")], check=True)
    return 0


def audit_large(limit: int = 1000) -> int:
    """For every module over `limit` lines: the names patched through the module object or by string, and whether
    the module's own code reads them (the split blockers)."""
    files = subprocess.run(["git", "ls-files", "engine", "scripts"], capture_output=True, text=True).stdout.split()
    for path in sorted(files):
        if not path.endswith(".py"):
            continue
        source = Path(path).read_text(encoding="utf-8")
        if source.count("\n") <= limit:
            continue
        _, items = statements(source)
        defined = {name for item in items for name in item.names}
        future = "from __future__ import annotations" in source
        read = set()
        for item in items:
            runtime, annotation = _loads(item.node, future)
            read |= (runtime | annotation) & defined
        sites = patch_sites(_module_name(path), defined)
        internal = sorted({site[3] for site in sites if site[3] in read})
        print(f"{path}: {source.count(chr(10))} lines, {len(sites)} patch sites, "
              f"patched names read inside: {', '.join(internal) or '-'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Split a large module by responsibility.")
    parser.add_argument("command", choices=("audit", "split", "show", "audit-large", "split-all"))
    parser.add_argument("--trailer", default="", help="split-all: a trailer line for the commit messages")
    parser.add_argument("name", nargs="?", help="a key of splits.SPLITS, or the path of a tools module (one module "
                                                "per tool class, see tools_spec)")
    args = parser.parse_args(argv)
    if args.command == "audit-large":
        return audit_large()
    if args.command == "split-all":
        return split_all(args.trailer)
    spec = splits.SPLITS[args.name] if args.name in splits.SPLITS else tools_spec(args.name)
    if args.command == "show":
        for part, names in sorted(spec.parts.items()):
            print(f"{part}: {', '.join(sorted(names))}")
        return 0
    return (0 if audit(spec)[0] else 1) if args.command == "audit" else split(spec)


if __name__ == "__main__":
    sys.exit(main())
