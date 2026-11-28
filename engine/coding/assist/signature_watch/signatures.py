"""Signatures of Python / JavaScript / Go definitions and their incompatible changes."""

from __future__ import annotations

import ast
import copy
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path


logger = logging.getLogger("engine.coding.assist.signature_watch")
CALL_LOOKAHEAD_LINES = 15        # a call spanning more lines is "unknown" (reported, never auto-resolved)
SITE_TEXT_CHARS = 80
MAX_LINE_CHARS = 2000

PYTHON_SUFFIXES = {".py", ".pyi"}
JS_SUFFIXES = {".js", ".mjs", ".cjs", ".jsx", ".ts", ".mts", ".cts", ".tsx"}
GO_SUFFIXES = {".go"}

JS_FUNCTION = re.compile(r"^[ \t]*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)\s*"
                         r"(?:<[^>(]*>)?\s*\(", re.MULTILINE)
JS_ARROW = re.compile(r"^[ \t]*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*(?::[^=\n]+)?=\s*(?:async\s+)?"
                      r"(?:function\b[^(\n]*)?\(", re.MULTILINE)
GO_FUNC = re.compile(r"^func\s+(?:\(\s*(?:\w+\s+)?\*?\s*([A-Za-z_]\w*)[^)]*\)\s*)?([A-Za-z_]\w*)\s*(?:\[[^\]]*\])?\s*\(",
                     re.MULTILINE)
DEFINITION_LINE = re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:def|function|func|class)\b")
COMMENT_LINE = re.compile(r"^\s*(?:#|//|/\*|\*)")
OPENERS, CLOSERS = "([{", ")]}"


# --------------------------------------------------------------------------- #
# Signatures
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class Param:
    name: str
    kind: str                     # posonly | pos | vararg | kwonly | varkw
    has_default: bool = False


@dataclass(frozen=True)
class Signature:
    name: str                     # qualified: "parse", "Cart.total"; a class stands for its constructor
    params: tuple[Param, ...]
    line: int
    display: str                  # "parse(text, *, strict)" (without self / cls)
    language: str                 # python | js | go
    member: bool = False          # method: called as obj.name(...)

    @property
    def bare(self) -> str:
        return self.name.rsplit(".", 1)[-1]

    def positional(self) -> list[Param]:
        return [p for p in self.params if p.kind in ("posonly", "pos")]

    def has(self, kind: str) -> bool:
        return any(p.kind == kind for p in self.params)

    def required(self) -> list[Param]:
        return [p for p in self.params if not p.has_default and p.kind not in ("vararg", "varkw")]


@dataclass
class SignatureChange:
    path: Path
    name: str
    kind: str                     # removed | params_changed
    old: Signature
    new: Signature | None
    reasons: list[str] = field(default_factory=list)

    def describe(self) -> str:
        if self.new is None:
            return f"removed {self.old.display}"
        return f"changed {self.old.display} -> {self.new.display} ({'; '.join(self.reasons)})"


@dataclass
class CallSite:
    path: Path
    line: int
    text: str
    rel: str = ""
    certain: bool = True          # resolved to the changed symbol AND the mismatch is certain (not "cannot tell")

    def label(self) -> str:
        return f"{self.rel or self.path.name}:{self.line} {self.text}"


def language_of(path: Path | str) -> str:
    suffix = Path(path).suffix.lower()
    if suffix in PYTHON_SUFFIXES:
        return "python"
    if suffix in JS_SUFFIXES:
        return "js"
    if suffix in GO_SUFFIXES:
        return "go"
    return ""


def _suffixes(language: str) -> set[str]:
    return {"python": PYTHON_SUFFIXES, "js": JS_SUFFIXES, "go": GO_SUFFIXES}.get(language, set())


def _public(name: str) -> bool:
    return not name.startswith("_")


# ---- Python


def _python_params(arguments: ast.arguments) -> tuple[Param, ...]:
    params: list[Param] = []
    positional = [*arguments.posonlyargs, *arguments.args]
    first_default = len(positional) - len(arguments.defaults)
    for number, arg in enumerate(positional):
        kind = "posonly" if number < len(arguments.posonlyargs) else "pos"
        params.append(Param(arg.arg, kind, number >= first_default))
    if arguments.vararg:
        params.append(Param(arguments.vararg.arg, "vararg", True))
    for arg, default in zip(arguments.kwonlyargs, arguments.kw_defaults):
        params.append(Param(arg.arg, "kwonly", default is not None))
    if arguments.kwarg:
        params.append(Param(arguments.kwarg.arg, "varkw", True))
    return tuple(params)


def _without_first(arguments: ast.arguments) -> ast.arguments:
    """The arguments without self / cls (defaults are right-aligned: dropping the first one keeps them)."""
    trimmed = copy.copy(arguments)
    if trimmed.posonlyargs:
        trimmed.posonlyargs = trimmed.posonlyargs[1:]
    elif trimmed.args:
        trimmed.args = trimmed.args[1:]
    return trimmed


def _decorator_names(node) -> set[str]:
    names = set()
    for decorator in node.decorator_list:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        names.add(ast.unparse(target).rsplit(".", 1)[-1])
    return names


def _python_function(node, qualname: str, member: bool) -> Signature:
    decorators = _decorator_names(node)
    arguments = node.args if "staticmethod" in decorators or not member else _without_first(node.args)
    return Signature(qualname, _python_params(arguments), node.lineno, f"{node.name}({ast.unparse(arguments)})",
                     "python", member)


def _dataclass_constructor(node: ast.ClassDef) -> Signature | None:
    """Constructor of a @dataclass without __init__: its annotated fields, in order."""
    if "dataclass" not in _decorator_names(node):
        return None
    params, shown = [], []
    for child in node.body:
        if isinstance(child, ast.AnnAssign) and isinstance(child.target, ast.Name):
            annotation = ast.unparse(child.annotation)
            if annotation.startswith(("ClassVar", "typing.ClassVar")):
                continue
            params.append(Param(child.target.id, "pos", child.value is not None))
            shown.append(child.target.id + ("=..." if child.value is not None else ""))
    return Signature(node.name, tuple(params), node.lineno, f"{node.name}({', '.join(shown)})", "python")


def _python_signatures(text: str) -> dict[str, Signature] | None:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return None
    found: dict[str, Signature] = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and _public(node.name):
            found[node.name] = _python_function(node, node.name, member=False)
        elif isinstance(node, ast.ClassDef) and _public(node.name):
            constructor = None
            for child in node.body:
                if not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                if child.name == "__init__":
                    signature = _python_function(child, node.name, member=True)
                    constructor = Signature(node.name, signature.params, node.lineno,
                                            signature.display.replace("__init__(", f"{node.name}(", 1), "python")
                elif _public(child.name) and not _decorator_names(child) & {"property", "setter", "getter", "deleter"}:
                    qualname = f"{node.name}.{child.name}"
                    found[qualname] = _python_function(child, qualname, member=True)
            constructor = constructor or _dataclass_constructor(node)
            if constructor is not None:
                found[node.name] = constructor
    return found


# ---- JavaScript / TypeScript / Go (regex, arity only)


def matching_close(text: str, start: int) -> int:
    """Index of the bracket closing the one at `start` (quotes skipped), -1 when it is not closed in `text`."""
    depth, quote, index = 0, "", start
    while index < len(text):
        char = text[index]
        if quote:
            if char == "\\":
                index += 1
            elif char == quote:
                quote = ""
        elif char in "\"'`":
            quote = char
        elif char in OPENERS:
            depth += 1
        elif char in CLOSERS:
            depth -= 1
            if depth == 0:
                return index
        index += 1
    return -1


def split_top_level(text: str, angles: bool = True) -> list[str]:
    """
    Comma-separated parts of an argument / parameter list, ignoring commas nested in brackets or strings (and in
    <generic> brackets; an unbalanced "<" is a comparison: `f(a < b, c)` is split again without them).
    """
    parts, depth, quote, current = [], 0, "", []
    angle = 0
    for index, char in enumerate(text):
        if quote:
            current.append(char)
            if char == quote and text[index - 1] != "\\":
                quote = ""
            continue
        if char in "\"'`":
            quote = char
        elif char in OPENERS:
            depth += 1
        elif char in CLOSERS:
            depth -= 1
        elif char == "<" and angles:
            angle += 1
        elif char == ">" and angle and text[index - 1] != "=":
            angle -= 1
        elif char == "," and depth == 0 and angle == 0:
            parts.append("".join(current))
            current = []
            continue
        current.append(char)
    if angle:
        return split_top_level(text, angles=False)
    parts.append("".join(current))
    return [part.strip() for part in parts if part.strip()]


def _js_params(raw: str) -> tuple[Param, ...]:
    params = []
    for number, piece in enumerate(split_top_level(raw)):
        if piece.startswith("this:") or piece.startswith("this :"):
            continue
        if piece.startswith("..."):
            params.append(Param(piece[3:].split(":")[0].strip() or f"rest{number}", "vararg", True))
            continue
        match = re.match(r"(?:public|private|protected|readonly|\s)*([A-Za-z_$][\w$]*)\s*(\?)?", piece)
        name = match.group(1) if match else f"arg{number}"
        optional = bool(match and match.group(2)) or re.search(r"(?<![=!<>])=(?!=|>)", piece) is not None
        params.append(Param(name, "pos", optional))
    return tuple(params)


def _go_params(raw: str) -> tuple[Param, ...]:
    params = []
    for number, piece in enumerate(split_top_level(raw)):
        name = piece.split()[0] if piece.split() else f"arg{number}"
        params.append(Param(name, "vararg" if "..." in piece else "pos", "..." in piece))
    return tuple(params)


def _regex_signatures(text: str, language: str) -> dict[str, Signature]:
    found: dict[str, Signature] = {}
    patterns = (JS_FUNCTION, JS_ARROW) if language == "js" else (GO_FUNC,)
    for pattern in patterns:
        for match in pattern.finditer(text):
            if language == "go":
                receiver, name = match.group(1), match.group(2)
            else:
                receiver, name = None, match.group(1)
            if not _public(name):
                continue
            opening = match.end() - 1
            closing = matching_close(text, opening)
            if closing < 0:
                continue
            raw = text[opening + 1:closing]
            if pattern is JS_ARROW and not re.search(r"=\s*(?:async\s+)?function\b", match.group(0)) \
                    and "=>" not in text[closing + 1:closing + 160].split("{", 1)[0]:
                continue                              # `const x = (a, b)` without an arrow: not a function
            params = _js_params(raw) if language == "js" else _go_params(raw)
            qualname = f"{receiver}.{name}" if receiver else name
            line = text.count("\n", 0, match.start()) + 1
            shown = re.sub(r"\s+", " ", raw.strip())
            display = f"{name}({shown})"
            found.setdefault(qualname, Signature(qualname, params, line, display[:160], language, bool(receiver)))
    return found


def signatures_of(path: Path | str, text: str | None) -> dict[str, Signature] | None:
    """Public signatures of a file's text (None: unsupported language or unparsable text)."""
    if text is None:
        return {}
    language = language_of(path)
    try:
        if language == "python":
            return _python_signatures(text)
        if language in ("js", "go"):
            return _regex_signatures(text, language)
    except Exception as exc:                       # best effort: a help, never a failure
        logger.debug("Signature extraction failed for %s: %s", path, exc)
    return None


# ---- Compatibility


def incompatibilities(old: Signature, new: Signature) -> list[str]:
    """Why calls written for `old` may break with `new` ([] = compatible)."""
    reasons: list[str] = []
    old_names = {p.name: p for p in old.params}
    new_names = {p.name: p for p in new.params}
    if new.language != "python":
        # arity languages: names are not part of the call
        old_required = len([p for p in old.positional() if not p.has_default])
        new_required = len([p for p in new.positional() if not p.has_default])
        old_max = None if old.has("vararg") else len(old.positional())
        new_max = None if new.has("vararg") else len(new.positional())
        if new_required > old_required:
            reasons.append(f"{new_required - old_required} more required argument(s)")
        if new_max is not None and (old_max is None or new_max < old_max):
            reasons.append(f"at most {new_max} argument(s) now")
        old_order = [p.name for p in old.positional()]
        new_order = [p.name for p in new.positional()]
        if not reasons and len(old_order) == len(new_order) and sorted(old_order) == sorted(new_order) \
                and old_order != new_order:
            reasons.append("parameters reordered")
        return reasons
    for param in new.params:
        if param.kind in ("vararg", "varkw"):
            continue
        before = old_names.get(param.name)
        if before is None:
            if not param.has_default:
                reasons.append(f"new required parameter {param.name}")
            continue
        if before.has_default and not param.has_default:
            reasons.append(f"{param.name} is now required")
        if before.kind in ("posonly", "pos") and param.kind == "kwonly":
            reasons.append(f"{param.name} is now keyword-only")
        elif before.kind == "pos" and param.kind == "posonly":
            reasons.append(f"{param.name} is now positional-only")
    for param in old.params:
        if param.kind in ("vararg", "varkw") or param.name in new_names:
            continue
        absorbed = new.has("varkw") if param.kind == "kwonly" else (new.has("vararg") and new.has("varkw"))
        if not absorbed:
            reasons.append(f"parameter {param.name} removed or renamed")
    if old.has("vararg") and not new.has("vararg"):
        reasons.append(f"*{next(p.name for p in old.params if p.kind == 'vararg')} removed")
    if old.has("varkw") and not new.has("varkw"):
        reasons.append(f"**{next(p.name for p in old.params if p.kind == 'varkw')} removed")
    common = [p.name for p in old.positional() if p.name in new_names and new_names[p.name].kind in ("posonly", "pos")]
    new_order = [p.name for p in new.positional() if p.name in common]
    if common != new_order:
        reasons.append("positional parameters reordered")
    else:
        old_index = {p.name: i for i, p in enumerate(old.positional())}
        new_index = {p.name: i for i, p in enumerate(new.positional())}
        if any(old_index[name] != new_index[name] for name in common):
            reasons.append("positional parameters shifted")
    return list(dict.fromkeys(reasons))


def _renamed(old: Signature, added: list[Signature]) -> bool:
    container = old.name.rpartition(".")[0]
    return any(s.name.rpartition(".")[0] == container and s.params == old.params for s in added)


def changed_signatures(path: Path | str, before: str | None, after: str | None) -> list[SignatureChange]:
    """Incompatible changes of public signatures between two versions of a file ([] when none or unsupported)."""
    try:
        old = signatures_of(path, before)
        new = signatures_of(path, after)
        if not old or new is None:
            return []
        added = [s for name, s in new.items() if name not in old]
        changes: list[SignatureChange] = []
        for name, signature in old.items():
            current = new.get(name)
            if current is None:
                if not _renamed(signature, added):
                    changes.append(SignatureChange(Path(path), name, "removed", signature, None, ["removed"]))
                continue
            reasons = incompatibilities(signature, current)
            if reasons:
                changes.append(SignatureChange(Path(path), name, "params_changed", signature, current, reasons))
        return changes
    except Exception as exc:
        logger.debug("changed_signatures failed for %s: %s", path, exc)
        return []


# --------------------------------------------------------------------------- #
# Which calls are calls of the changed symbol (resolution through the file's own imports)
# --------------------------------------------------------------------------- #

CERTAIN, POSSIBLE = "certain", "possible"
