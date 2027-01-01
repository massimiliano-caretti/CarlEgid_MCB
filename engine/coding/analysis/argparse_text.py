"""
Texts argparse cannot print: a program whose `--help` ends in a traceback although every test of its options passes.

argparse formats `usage`, `help` and (when they name %(prog)) `description`, `epilog` and `version` with the % operator,
only when they are shown. A lone % ("keep 100% of the files") or a leftover of optparse ("%prog", "%default") is then
"ValueError: unsupported format character" at the first --help, and no import, test or linter sees it before. In 2 of 3
recorded failures of a move from optparse to argparse (2026-12-23/24) this was the only thing wrong.

argparse_problems(tree)    [(line, what is wrong and what to write)] in the order of the file; write_smells.smell_note
                           shows those of the lines a write changed

The text is formatted as argparse does it, so only what would really fail is reported. Texts that are not literals are
not judged; of an f-string the literal parts are.
"""

from __future__ import annotations

import ast

PROG = frozenset({"prog"})
# What `_expand_help` knows of an action (vars(action) and prog)
OF_ACTION = frozenset({"prog", "option_strings", "dest", "nargs", "const", "default", "type", "choices", "required",
                       "help", "metavar", "container", "deprecated"})
OF_PARSER = ("usage", "description", "epilog")


class _Values(dict):
    """A value for the known names: an int, which every conversion (%s, %d, %.2f) accepts."""

    def __init__(self, names: frozenset[str], any_name: bool):
        super().__init__()
        self.names, self.any_name = names, any_name

    def __missing__(self, key: str) -> int:
        if key in self.names or self.any_name:
            return 1
        raise KeyError(key)


def _literal(node: ast.expr | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(part.value if isinstance(part, ast.Constant) else "x" for part in node.values)
    return None


def _why(text: str, names: frozenset[str], any_name: bool = False) -> str:
    try:
        text % _Values(names, any_name)
    except KeyError as exc:
        return f"%({exc.args[0]}) is not known there"
    except (ValueError, TypeError) as exc:
        return str(exc)
    return ""


def _texts(call: ast.Call) -> list[tuple[str, ast.expr, frozenset[str], bool]]:
    """(argument, node, known names, any name) of the texts of one call that argparse formats."""
    name = call.func.attr if isinstance(call.func, ast.Attribute) else call.func.id if isinstance(call.func, ast.Name) else ""
    given = {keyword.arg: keyword.value for keyword in call.keywords if keyword.arg}
    if name == "add_argument":
        action = given.get("action")
        own = action is not None and _literal(action) is None              # an action class may know more names
        found = [("help", given["help"], OF_ACTION, own)] if "help" in given else []
        return found + ([("version", given["version"], PROG, False)] if "version" in given else [])
    if name in ("ArgumentParser", "add_parser"):
        found = [(key, given[key], PROG, False) for key in OF_PARSER if key in given]
        return found + ([("help", given["help"], OF_ACTION, False)] if "help" in given else [])
    return []


def _imports_argparse(tree: ast.AST) -> bool:
    return any(isinstance(node, ast.Import) and any(alias.name == "argparse" for alias in node.names)
               or isinstance(node, ast.ImportFrom) and node.module == "argparse" for node in ast.walk(tree))


def argparse_problems(tree: ast.AST) -> list[tuple[int, str]]:
    if not _imports_argparse(tree):
        return []
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        for argument, value, names, any_name in _texts(node):
            literal = _literal(value)
            if literal is None or "%" not in literal or (argument not in ("usage", "help") and "%(prog)" not in literal):
                continue                                 # argparse prints these as they are
            if why := _why(literal, names, any_name):
                found.append((value.lineno, f"argparse cannot print this {argument} text, --help would crash ({why}): "
                              "write %(prog)s for the program, %(default)s for the default value, %% for a percent sign"))
    return sorted(found)


__all__ = ["argparse_problems"]
