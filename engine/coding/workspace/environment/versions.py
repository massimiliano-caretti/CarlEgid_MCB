"""Version warnings on edited code: syntax and library additions newer than the installed versions."""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

from engine.coding.workspace.environment.collection import cached_facts
from engine.coding.workspace.environment.facts import EnvironmentFacts, _compare, _version_text


# --------------------------------------------------------------------------- #
# Version warnings on edited code
# --------------------------------------------------------------------------- #

PY_STDLIB_ADDITIONS: dict[str, tuple[int, int]] = {
    "zoneinfo": (3, 9), "graphlib": (3, 9), "tomllib": (3, 11), "functools.cache": (3, 9), "math.lcm": (3, 9),
    "asyncio.to_thread": (3, 9), "random.randbytes": (3, 9), "itertools.pairwise": (3, 10), "typing.TypeAlias": (3, 10),
    "typing.ParamSpec": (3, 10), "typing.TypeGuard": (3, 10), "typing.Concatenate": (3, 10),
    "statistics.correlation": (3, 10), "contextlib.aclosing": (3, 10), "bisect.bisect_key": (3, 10),
    "datetime.UTC": (3, 11), "typing.Self": (3, 11), "typing.Never": (3, 11), "typing.LiteralString": (3, 11),
    "typing.assert_never": (3, 11), "typing.reveal_type": (3, 11), "typing.Required": (3, 11),
    "typing.NotRequired": (3, 11), "typing.dataclass_transform": (3, 11), "typing.TypeVarTuple": (3, 11),
    "typing.Unpack": (3, 11), "asyncio.TaskGroup": (3, 11), "asyncio.timeout": (3, 11), "asyncio.Runner": (3, 11),
    "contextlib.chdir": (3, 11), "enum.StrEnum": (3, 11), "enum.verify": (3, 11), "math.cbrt": (3, 11),
    "math.exp2": (3, 11), "operator.call": (3, 11), "hashlib.file_digest": (3, 11), "ExceptionGroup": (3, 11),
    "itertools.batched": (3, 12), "typing.override": (3, 12), "calendar.Month": (3, 12), "math.sumprod": (3, 12),
    "warnings.deprecated": (3, 13), "copy.replace": (3, 13), "typing.ReadOnly": (3, 13), "typing.TypeIs": (3, 13),
}
JS_ADDITIONS: list[tuple[re.Pattern, tuple[int, ...], str]] = [
    (re.compile(r"\bObject\.hasOwn\("), (16, 9), "Object.hasOwn"),
    (re.compile(r"\bstructuredClone\("), (17, 0), "structuredClone"),
    (re.compile(r"\bAbortSignal\.timeout\("), (17, 3), "AbortSignal.timeout"),
    (re.compile(r"\.findLast(?:Index)?\("), (18, 0), "Array.prototype.findLast"),
    (re.compile(r"""from\s+['"]node:test['"]|require\(\s*['"]node:test['"]\)"""), (18, 0), "node:test"),
    (re.compile(r"\.(?:toSorted|toReversed|toSpliced)\("), (20, 0), "Array.prototype.toSorted/toReversed/toSpliced"),
    (re.compile(r"\bAbortSignal\.any\("), (20, 3), "AbortSignal.any"),
    (re.compile(r"\bimport\.meta\.(?:dirname|filename)\b"), (20, 11), "import.meta.dirname / filename"),
    (re.compile(r"\bprocess\.loadEnvFile\("), (20, 12), "process.loadEnvFile"),
    (re.compile(r"\b(?:Object|Map)\.groupBy\("), (21, 0), "Object.groupBy / Map.groupBy"),
    (re.compile(r"\bPromise\.withResolvers\("), (22, 0), "Promise.withResolvers"),
    (re.compile(r"\bArray\.fromAsync\("), (22, 0), "Array.fromAsync"),
    (re.compile(r"\.(?:union|intersection|symmetricDifference|isSubsetOf|isSupersetOf|isDisjointFrom)\(\s*new Set\b"),
     (22, 0), "Set methods (union, intersection, ...)"),
    (re.compile(r"""['"]node:sqlite['"]"""), (22, 5), "node:sqlite"),
    (re.compile(r"\bRegExp\.escape\("), (24, 0), "RegExp.escape"),
    (re.compile(r"\bPromise\.try\("), (23, 0), "Promise.try"),
]
GO_ADDITIONS: list[tuple[re.Pattern, tuple[int, ...], str]] = [
    (re.compile(r'"(?:slices|maps|cmp|log/slog)"'), (1, 21), "the slices / maps / cmp / log/slog packages"),
    (re.compile(r"(?<![.\w])(?:min|max)\(\s*[\w.]+\s*,"), (1, 21), "the min / max builtins"),
    (re.compile(r"(?<![.\w])clear\(\s*\w+\s*\)"), (1, 21), "the clear builtin"),
    (re.compile(r"\bfor\s+(?:\w+\s*:=\s*)?range\s+\d+\s*\{"), (1, 22), "range over an integer"),
    (re.compile(r'"iter"|\biter\.Seq\b'), (1, 23), "the iter package / range-over-func"),
    (re.compile(r'"(?:unique|weak)"'), (1, 23), "the unique / weak packages"),
]


def _python_uses(text: str) -> set[str]:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return set()
    aliases: dict[str, str] = {}
    used: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                aliases[alias.asname or alias.name.split(".")[0]] = alias.name if alias.asname else alias.name.split(".")[0]
                used.add(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            used.add(node.module)
            for alias in node.names:
                used.add(f"{node.module}.{alias.name}")
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in aliases:
            used.add(f"{aliases[node.value.id]}.{node.attr}")
        elif isinstance(node, ast.Name) and node.id == "ExceptionGroup":
            used.add("ExceptionGroup")
    return used


def _python_syntax_problem(text: str, version: tuple[int, ...]) -> str:
    target = (3, max(7, version[1])) if len(version) > 1 and version[0] == 3 else None
    if target is None or target >= sys.version_info[:2]:
        return ""                                        # the agent's parser cannot judge newer syntax
    try:
        ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return ""                                        # a plain syntax error: the static checks report it
    try:
        ast.parse(text, feature_version=target)
    except SyntaxError as exc:
        return f"line {exc.lineno}: {exc.msg}"
    except (ValueError, RecursionError):
        return ""
    return ""


def version_warnings(relative: str, text: str, facts: EnvironmentFacts) -> list[str]:
    """Uses of language features / APIs newer than the installed version (cheap pattern checks)."""
    suffix = Path(relative).suffix.lower()
    warnings: list[str] = []
    if suffix in (".py", ".pyw") and facts.versions.get("python"):
        version = facts.versions["python"]
        problem = _python_syntax_problem(text, version)
        if problem:
            warnings.append(f"{relative}: syntax not available in Python {_version_text(version[:2])} "
                            f"(the project's interpreter): {problem}")
        for name in sorted(_python_uses(text)):
            needed = PY_STDLIB_ADDITIONS.get(name)
            if needed and tuple(version[:2]) < needed:
                warnings.append(f"{relative}: {name} needs Python {needed[0]}.{needed[1]}, the project's interpreter "
                                f"is {_version_text(version)}")
    elif suffix in (".js", ".mjs", ".cjs", ".ts", ".mts", ".cts") and facts.versions.get("node"):
        node_code = facts.node_runtime_code or re.search(r"""require\(|from\s+['"]node:""", text)
        if node_code:
            for pattern, needed, label in JS_ADDITIONS:
                if pattern.search(text) and _compare(facts.versions["node"], needed) < 0:
                    warnings.append(f"{relative}: {label} needs Node {_version_text(needed)}, installed Node is "
                                    f"{_version_text(facts.versions['node'])}")
    elif suffix == ".go" and (facts.go_language or facts.versions.get("go")):
        target = facts.go_language or facts.versions["go"]
        if facts.versions.get("go") and facts.go_language:
            target = min(facts.go_language, facts.versions["go"])
        for pattern, needed, label in GO_ADDITIONS:
            if pattern.search(text) and _compare(target, needed) < 0:
                warnings.append(f"{relative}: {label} needs Go {_version_text(needed)}, the module targets/installed "
                                f"Go is {_version_text(target)}")
    return warnings


def new_version_warnings(relative: str, current: str, original: str | None, facts: EnvironmentFacts) -> list[str]:
    """Only the warnings the edit introduced (the original file did not have them)."""
    now = version_warnings(relative, current, facts)
    if not now or original is None:
        return now
    before = set(re.sub(r"line \d+", "", w) for w in version_warnings(relative, original, facts))
    return [w for w in now if re.sub(r"line \d+", "", w) not in before]


def version_note(root: Path, path: Path, original: str | None) -> str:
    """Note for the model after an edit ("" when nothing to say or the facts are not collected yet)."""
    facts = cached_facts(root)
    if facts is None:
        return ""
    try:
        relative = Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
        current = Path(path).read_text(encoding="utf-8", errors="replace")[:500_000]
    except (OSError, ValueError):
        return ""
    warnings = new_version_warnings(relative, current, original, facts)
    if not warnings:
        return ""
    return ("[Installed versions check] The code you just wrote may not run with the versions installed for this "
            "project:\n" + "\n".join(f"- {w}" for w in warnings[:6]) +
            "\nUse an alternative available in the installed version (or tell the user an upgrade is needed).")
