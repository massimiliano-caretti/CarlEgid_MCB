"""
Ops on ONE named function, React component or class of a react / code artifact (docs/ARTIFACTS.md §6 "Targeted
edits"), found by its name:

    text = apply(text, ops, path)       # Problem (one short line) when an op cannot be applied

  replace   text = the whole new definition, from its first line (export / function / const / def / class)
  delete    the definition goes
  add       text = a new definition, after the one named in at (no at: at the end of the file)

JavaScript / JSX / TypeScript: `function Name`, `const|let|var Name =` (an arrow function, memo(...), styled...),
`class Name`, each optionally after `export` / `export default` / `async`. Its end is the first later line at the
same indentation that starts with `}` `)` or `]` (a one-line definition ends on its own line), and the brackets
between must balance: a definition whose end cannot be told is refused ("use edits"), never guessed.
Python: `def Name` / `async def Name` / `class Name`, with its decorators, to its last indented line.
"""

from __future__ import annotations

import re

from engine.assistant.artifacts.edits.common import Problem, label, text_of

JS_DEFINITION = (r"^(?P<indent>[ \t]*)(?:export\s+(?:default\s+)?)?(?:async\s+)?"
                 r"(?:function\s*\*?\s*{name}\s*[(<]|(?:const|let|var)\s+{name}\s*[=:]|class\s+{name}\b)")
PY_DEFINITION = r"^(?P<indent>[ \t]*)(?:async\s+)?(?:def|class)\s+{name}\b"
JS_NAMES = re.compile(r"^[ \t]*(?:export\s+(?:default\s+)?)?(?:async\s+)?(?:function\s*\*?\s*([A-Za-z_$][\w$]*)|"
                      r"(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:\(|function|[A-Za-z_$][\w$]*\s*=>|"
                      r"React\.|memo|forwardRef|styled)|class\s+([A-Za-z_$][\w$]*))", re.M)
PY_NAMES = re.compile(r"^[ \t]*(?:async\s+)?(?:def|class)\s+([A-Za-z_]\w*)", re.M)
NOISE = {"function", "component", "class", "def", "const", "let", "var", "the", "export", "default", "async",
         "method", "funzione", "componente", "classe"}
OPENERS, CLOSERS = "{([", "})]"


def is_python(path: str) -> bool:
    return path.lower().endswith((".py", ".pyw"))


def name_of(value: object) -> str:
    """The identifier an op names: "Card", "function Card", "<Card />", "Card()", "the Card component"."""
    words = re.findall(r"[A-Za-z_$][\w$]*", str(value or ""))
    names = [word for word in words if word.lower() not in NOISE]
    return names[0] if names else ""


def defined(text: str, path: str) -> list[str]:
    """The names this file defines at any depth (for the "no such function" line)."""
    if is_python(path):
        return PY_NAMES.findall(text)
    return [next(name for name in found if name) for found in JS_NAMES.findall(text)]


def _indent(line: str) -> str:
    return line[:len(line) - len(line.lstrip())]


def _balance(lines: list[str]) -> int:
    """Openers minus closers, outside // comments (strings are not skipped: a rare brace in one refuses the op)."""
    total = 0
    for line in lines:
        code = re.sub(r"(^|\s)//.*$", "", line)
        total += sum(code.count(char) for char in OPENERS) - sum(code.count(char) for char in CLOSERS)
    return total


def _js_span(lines: list[str], first: int, head: str, name: str) -> tuple[int, int]:
    following = next((line.strip() for line in lines[first + 1:] if line.strip()), "")
    if _balance(lines[first:first + 1]) == 0 and not following.startswith("{"):
        return first, first + 1                                   # const Name = () => <p/>;
    indent = _indent(lines[first])
    for index in range(first + 1, len(lines)):
        line = lines[index]
        if line.strip() and _indent(line) == indent and line.strip()[0] in CLOSERS:
            if _balance(lines[first:index + 1]) == 0:
                return first, index + 1
            break
        if line.strip() and len(_indent(line)) < len(indent):
            break
    raise Problem(f"{head}: where {name} ends cannot be told safely: use edits with its text")


def _py_span(lines: list[str], first: int) -> tuple[int, int]:
    indent = len(_indent(lines[first]))
    start = first
    while start > 0 and lines[start - 1].strip().startswith("@") and len(_indent(lines[start - 1])) == indent:
        start -= 1
    end = first + 1
    for index in range(first + 1, len(lines)):
        line = lines[index]
        if line.strip() and len(_indent(line)) <= indent:
            break
        if line.strip():
            end = index + 1
    return start, end


def find(text: str, path: str, wanted: str, head: str) -> tuple[int, int]:
    """(first, end) 0-based line span of the one definition of `wanted`; Problem when none or several."""
    lines = text.split("\n")
    pattern = re.compile((PY_DEFINITION if is_python(path) else JS_DEFINITION).format(name=re.escape(wanted)))
    hits = [index for index, line in enumerate(lines) if pattern.match(line)]
    if not hits:
        names = ", ".join(dict.fromkeys(defined(text, path)).keys()) or "none found"
        raise Problem(f"{head}: no function, component or class named {wanted} (the file defines: {names[:300]})")
    if len(hits) > 1:
        where = ", ".join(str(index + 1) for index in hits[:6])
        raise Problem(f"{head}: {wanted} is defined {len(hits)} times (lines {where}): use edits with its text")
    if is_python(path):
        return _py_span(lines, hits[0])
    return _js_span(lines, hits[0], head, wanted)


def _shifted(block: str, indent: str) -> list[str]:
    """The block's lines moved so that its first line has `indent` (the others keep their place relative to it)."""
    lines = block.strip("\n").split("\n")
    given = _indent(lines[0])
    out = []
    for line in lines:
        if not line.strip():
            out.append("")
        elif line.startswith(given):
            out.append(indent + line[len(given):])
        else:
            out.append(indent + line.lstrip())
    return out


def apply_one(text: str, item: dict, number: int, path: str) -> str:
    head = label(number, item)
    name = str(item.get("op") or "")
    wanted = name_of(item.get("at"))
    lines = text.split("\n")
    if name == "add" and not wanted:
        block = text_of(item, "the new definition")
        body = text.rstrip("\n")
        return body + "\n\n" + "\n".join(_shifted(block, "")) + "\n"
    if not wanted:
        raise Problem(f"{head}: give at = the name of the function, component or class")
    first, end = find(text, path, wanted, head)
    indent = _indent(lines[first])
    if name in ("replace", "set"):
        new = _shifted(text_of(item, f"the whole new {wanted}"), indent)
        return "\n".join(lines[:first] + new + lines[end:])
    if name == "delete":
        after = lines[end:]
        if first > 0 and not lines[first - 1].strip() and after and not after[0].strip():
            after = after[1:]                               # no double blank line where it was
        return "\n".join(lines[:first] + after)
    if name == "add":
        new = _shifted(text_of(item, "the new definition"), indent)
        return "\n".join(lines[:end] + [""] + new + lines[end:])
    raise Problem(f"{head}: unknown op; use replace, add or delete")


def apply(text: str, ops: list[dict], path: str) -> str:
    for number, item in enumerate(ops, 1):
        text = apply_one(text, item, item.get("_n") or number, path)
    return text


__all__ = ["apply", "defined", "find", "name_of"]
