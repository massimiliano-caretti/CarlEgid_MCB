"""What a file says about a changed symbol: its imports, aliases and receivers (resolve_call)."""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from pathlib import Path

from engine.coding.assist.signature_watch.signatures import CERTAIN, POSSIBLE
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.coding.assist.signature_watch.signatures import Signature, SignatureChange


# --------------------------------------------------------------------------- #
# Call sites
# --------------------------------------------------------------------------- #

def _call_pattern(signature: Signature) -> re.Pattern:
    """A call of the symbol's bare name with what precedes it: group "qual" = the receiver / qualifier chain."""
    name = re.escape(signature.bare)
    return re.compile(rf"(?P<qual>(?:[A-Za-z_$][\w$]*\s*(?:\([^()\n]*\))?\s*\.\s*)*)(?<![\w$]){name}\s*\(")


@dataclass
class _FileFacts:
    """What one file says about the changed symbol: the names that refer to it or to its module / class."""
    own: bool                                       # the file defines the symbol
    direct: set[str] = field(default_factory=set)   # local names bound to the symbol itself
    modules: set[str] = field(default_factory=set)  # local names bound to the symbol's module
    classes: set[str] = field(default_factory=set)  # members: local names bound to the class
    instances: set[str] = field(default_factory=set)  # members: variables assigned from the class
    star: bool = False                              # `from <module> import *`
    reexport: bool = False                          # imported from a parent package (a likely re-export)


def _module_names(change: SignatureChange, root: Path | None) -> list[str]:
    """Dotted names the changed file may be imported as: "pkg.lib", and without a leading src. / lib. folder."""
    try:
        relative = change.path.resolve().relative_to(root.resolve()) if root else Path(change.path.name)
    except (ValueError, OSError):
        relative = Path(change.path.name)
    parts = list(relative.with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    names = []
    for start in range(len(parts)):
        names.append(".".join(parts[start:]))
    return [name for name in names if name]


def _python_import_nodes(text: str) -> list[tuple[int, str, list[tuple[str, str]]]]:
    """(level, module, [(name, alias)]) of every import; `import a.b as c` -> (0, "", [("a.b", "c")])."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        found = []
        for match in re.finditer(r"^[ \t]*from[ \t]+(\.*)([\w.]*)[ \t]+import[ \t]+([\w, \t*]+)$", text, re.MULTILINE):
            names = [(item.split(" as ")[0].strip(), (item.split(" as ")[-1]).strip())
                     for item in match.group(3).split(",") if item.strip()]
            found.append((len(match.group(1)), match.group(2), names))
        for match in re.finditer(r"^[ \t]*import[ \t]+([\w.]+)(?:[ \t]+as[ \t]+(\w+))?[ \t]*$", text, re.MULTILINE):
            found.append((0, "", [(match.group(1), match.group(2) or "")]))
        return found
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            found.append((node.level, node.module or "", [(a.name, a.asname or a.name) for a in node.names]))
        elif isinstance(node, ast.Import):
            found.append((0, "", [(a.name, a.asname or "") for a in node.names]))
    return found


def _absolute(level: int, module: str, path: Path, root: Path | None) -> str:
    """The absolute dotted module of a (relative) import written in `path`."""
    if not level:
        return module
    try:
        parts = list(path.resolve().relative_to(root.resolve()).parent.parts) if root else [path.parent.name]
    except (ValueError, OSError):
        parts = [path.parent.name]
    base = parts[:len(parts) - (level - 1)] if level > 1 else parts
    return ".".join([*base, *([module] if module else [])])


def _python_facts(text: str, path: Path, change: SignatureChange, modules: list[str],
                  root: Path | None = None) -> _FileFacts:
    own = path.resolve() == change.path.resolve()
    facts = _FileFacts(own)
    container = change.old.name.split(".")[0] if change.old.member else ""
    target = container or change.old.bare
    module_set = set(modules)
    parents = {name.rsplit(".", 1)[0] for name in modules if "." in name}
    lasts = {name.rsplit(".", 1)[-1] for name in modules}
    for level, module, names in _python_import_nodes(text):
        if not level and not module:                  # import a.b [as c]
            for dotted, alias in names:
                if dotted in module_set:
                    facts.modules.add(alias or dotted)
            continue
        absolute = _absolute(level, module, path, root)
        from_changed = absolute in module_set
        from_parent = absolute in parents
        for original, alias in names:
            if original == "*":
                facts.star = facts.star or from_changed
            elif from_changed and original == target:
                (facts.classes if container else facts.direct).add(alias)
            elif from_parent and original == target:
                facts.reexport = True                 # `from pkg import parse`: probably re-exported by pkg
                (facts.classes if container else facts.direct).add(alias)
            elif from_parent and original in lasts:
                facts.modules.add(alias)              # `from pkg import lib` -> lib.parse(
    if own:
        (facts.classes if container else facts.direct).add(target)
    for name in list(facts.classes):
        for assigned in re.finditer(rf"(?<![\w.])([A-Za-z_]\w*)\s*(?::[^=\n]+)?=\s*{re.escape(name)}\s*\(", text):
            facts.instances.add(assigned.group(1))
    return facts


def _js_facts(text: str, path: Path, change: SignatureChange) -> _FileFacts:
    own = path.resolve() == change.path.resolve()
    facts = _FileFacts(own)
    stem = change.path.stem if change.path.stem != "index" else change.path.parent.name
    bare = change.old.bare

    def from_changed(specifier: str) -> bool:
        if not specifier.startswith("."):
            return False
        last = specifier.rstrip("/").rsplit("/", 1)[-1]
        last = re.sub(r"\.(?:[mc]?[jt]sx?)$", "", last)
        return last == stem or (last == "index" and specifier.rstrip("/").rsplit("/", 2)[-2:-1] == [stem])

    for match in re.finditer(r"""import\s+([^'";]+?)\s+from\s+['"]([^'"]+)['"]""", text):
        clause, specifier = match.group(1), match.group(2)
        if not from_changed(specifier):
            continue
        named = re.search(r"\{([^}]*)\}", clause)
        for item in (named.group(1).split(",") if named else []):
            original, _, alias = item.strip().partition(" as ")
            if original.strip() == bare:
                facts.direct.add((alias or original).strip())
        namespace = re.search(r"\*\s+as\s+([\w$]+)", clause)
        if namespace:
            facts.modules.add(namespace.group(1))
    for match in re.finditer(r"""(?:const|let|var)\s+(\{[^}]*\}|[\w$]+)\s*=\s*require\(\s*['"]([^'"]+)['"]\s*\)""",
                             text):
        binding, specifier = match.group(1), match.group(2)
        if not from_changed(specifier):
            continue
        if binding.startswith("{"):
            for item in binding.strip("{}").split(","):
                original, _, alias = item.strip().partition(":")
                if original.strip() == bare:
                    facts.direct.add((alias or original).strip())
        else:
            facts.modules.add(binding)
    if own:
        facts.direct.add(bare)
    return facts


def _go_facts(text: str, path: Path, change: SignatureChange) -> _FileFacts:
    same_package = path.resolve().parent == change.path.resolve().parent
    facts = _FileFacts(path.resolve() == change.path.resolve())
    folder = change.path.resolve().parent.name
    for match in re.finditer(r'^\s*(?:import\s+)?([\w.]+\s+)?"([^"]+)"', text, re.MULTILINE):
        alias, import_path = (match.group(1) or "").strip(), match.group(2)
        if import_path.rstrip("/").rsplit("/", 1)[-1] == folder and alias not in ("_", "."):
            facts.modules.add(alias or folder)
    if same_package:
        if change.old.member:
            facts.classes.add(change.old.name.split(".")[0])
        else:
            facts.direct.add(change.old.bare)
    return facts


def file_facts(text: str, path: Path, change: SignatureChange, root: Path | None = None) -> _FileFacts:
    language = change.old.language
    if language == "python":
        return _python_facts(text, path, change, _module_names(change, root), root)
    if language == "js":
        return _js_facts(text, path, change)
    return _go_facts(text, path, change)


def _qualifier(raw: str) -> list[str]:
    """`a.b(x).` -> ["a", "b()"]: the receiver chain before the called name ([] = unqualified)."""
    raw = re.sub(r"\s+", "", raw or "").rstrip(".")
    if not raw:
        return []
    return [re.sub(r"\(.*\)$", "()", part) for part in raw.split(".")]


def _enclosing_class(lines: list[str], index: int) -> str:
    """Name of the Python class whose body contains lines[index] ("" when none)."""
    indent = len(lines[index]) - len(lines[index].lstrip())
    for number in range(index - 1, -1, -1):
        line = lines[number]
        if not line.strip():
            continue
        current = len(line) - len(line.lstrip())
        if current < indent:
            match = re.match(r"\s*class\s+(\w+)", line)
            if match:
                return match.group(1)
            indent = current
            if current == 0:
                return ""
    return ""


def resolve_call(facts: _FileFacts, change: SignatureChange, qualifier: list[str], lines: list[str],
                 index: int) -> str | None:
    """CERTAIN / POSSIBLE / None (not a call of the changed symbol) for one call site."""
    if change.old.member:
        container = change.old.name.split(".")[0]
        if not qualifier:
            return None                               # a bare call is never a method call
        receiver = qualifier[-1]
        if len(qualifier) == 1 and receiver in ("self", "cls", "this"):
            if facts.own and change.old.language == "python" and _enclosing_class(lines, index) == container:
                return CERTAIN
            return POSSIBLE if facts.own or facts.classes else None
        if receiver.rstrip("()") in facts.classes and len(qualifier) <= 2:
            return CERTAIN                            # Cart.add( / Cart(...).add( / mod.Cart(...).add(
        if len(qualifier) == 2 and qualifier[0] in facts.modules and qualifier[1].rstrip("()") == container:
            return CERTAIN
        if len(qualifier) == 1 and receiver in facts.instances:
            return CERTAIN                            # cart = Cart(...); cart.add(
        if change.old.language == "go" and (facts.classes or facts.modules):
            return POSSIBLE
        return POSSIBLE if facts.classes and len(qualifier) == 1 else None
    if not qualifier:
        if change.old.bare in facts.direct:
            return POSSIBLE if facts.reexport and not facts.own else CERTAIN
        return POSSIBLE if facts.star else None
    dotted = ".".join(qualifier)
    if dotted in facts.modules or (len(qualifier) == 1 and qualifier[0] in facts.modules):
        return CERTAIN                                # lib.parse( / pkg.lib.parse(
    return None                                       # ast.parse(, json.parse(, other.parse(
