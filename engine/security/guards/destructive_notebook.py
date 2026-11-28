"""
Jupyter code cells (edit_notebook run=true) for the destructive command guard (review 2026-10-29).

The kernel is IPython: besides Python a cell runs shell lines (`!cmd`, `x = !cmd`, `%system cmd`, `%sx cmd`) and
whole shell cells (`%%bash`, `%%sh`, `%%script bash`). notebook_parts() splits the cells into the Python code (every
cell that parses, joined so a name bound in one cell is known in the next; magic lines become `pass`), the shell
texts (judged as shell lines) and what cannot be analysed (a cell that is not valid Python, another interpreter):
those are confirmed, fail closed. One bad cell never hides the others.
"""

from __future__ import annotations

import ast
import re

from engine.security.guards.destructive_commands import Candidate
from engine.security.shell.shell_unwrap import Invocation

SHELL_LINE = re.compile(r"^\s*(?:[A-Za-z_][\w\s,]*=\s*)?(?:!!?|%(?:system|sx)\b)(.*)$")
MAGIC_LINE = re.compile(r"^\s*(?:[%!?]|[\w.\[\]]+\?\??\s*$)")       # other line magics, `obj?` help
SHELL_CELLS = {"bash", "sh", "system", "sx"}
SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}
PYTHONS = {"python", "python3", "ipython", "pypy", "pypy3"}
PYTHON_CELLS = {"time", "timeit", "capture", "prun", "debug", "python", "python3", "pypy", "pypy3"}
DISPLAY_CELLS = {"html", "markdown", "latex", "svg", "javascript", "js"}        # rendered, nothing runs in the kernel
PYTHON_EXPANSION = re.compile(r"\{[^{}]*\}")                       # IPython's {expr} in a shell line: unknown value


def _python_lines(source: str, shells: list[str]) -> str:
    lines = []
    for line in source.splitlines():
        shell = SHELL_LINE.match(line)
        if shell or MAGIC_LINE.match(line):
            if shell:
                shells.append(PYTHON_EXPANSION.sub("$X", shell.group(1)))
            line = line[:len(line) - len(line.lstrip())] + "pass"   # keeps an indented block valid
        lines.append(line)
    return "\n".join(lines)


def notebook_parts(cells: list[str]) -> tuple[list[str], list[str], list[str]]:
    """(Python code of each cell that parses, shell texts the cells run, cells that cannot be analysed)."""
    python, shells, opaque = [], [], []
    for source in cells:
        stripped = source.lstrip()
        if stripped.startswith("%%"):
            header, _, body = stripped.partition("\n")
            words = header[2:].split()
            magic = words[0] if words else ""
            program = next((w.rsplit("/", 1)[-1] for w in words[1:] if not w.startswith("-")), "")
            if magic in SHELL_CELLS or magic == "script" and program in SHELLS:
                shells.append(body)
                continue
            if magic in DISPLAY_CELLS:
                continue
            if not (magic in PYTHON_CELLS or magic == "script" and program in PYTHONS):
                opaque.append(source)                                # %%writefile, %%perl, an unknown magic: asked
                continue
            source = body                                            # %%time, %%capture, %%script python: Python
        code = _python_lines(source, shells)
        try:
            ast.parse(code)
        except (SyntaxError, ValueError, RecursionError, MemoryError):
            opaque.append(source)
            continue
        python.append(code)
    return python, shells, opaque


def notebook_candidates(cells: list[str]) -> list[Candidate]:
    from engine.security.guards.destructive_python import python_candidates
    from engine.security.guards.destructive_rules import shell_candidates

    python, shells, opaque = notebook_parts(cells)
    joined = "\n".join(python)
    try:
        ast.parse(joined)                                            # one module: a path bound in a cell is known
        found = python_candidates(joined) if joined.strip() else []
    except (SyntaxError, ValueError):
        found = [candidate for code in python for candidate in python_candidates(code)]
    except (RecursionError, MemoryError):
        found = [Candidate("unknown", Invocation([]), data={"text": joined[:200]})]
    for text in shells:
        found.extend(shell_candidates(text))
    found.extend(Candidate("unknown", Invocation([]), data={"text": text[:200]}) for text in opaque)
    return found
