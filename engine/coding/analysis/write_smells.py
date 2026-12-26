"""
Mistakes of written Python that no linter reports and that make a program look fine while it does nothing
(live 2026-11-06, FACE_TAG: core/engine.py loaded "models/retinaface_resnet50.onnx", a file nobody had, and wrapped the
detection in `except Exception: detected_faces = []`, so every frame silently had no face).

  missing_resources(text, file, root)   string literals naming a model weights file (.onnx, .pt, .pb...) by a relative
                                        path that exists neither from the project nor from the file's folder
  silent_handlers(text)                 `except Exception as e:` whose body never uses e and neither raises, nor calls
                                        anything (log, print, warn), nor returns something else than a constant
  help_formats(tree)                    argparse help / usage texts with a bare "%": argparse formats them with "%", so
                                        --help raises (2026-12-23/24: optparse's "%default" kept in two of ten recorded
                                        moves to argparse, with every visible test green)
  smell_note(...)                       the WARNING block of the write tool's result, for the lines this write changed

Pure functions of the text (plus existence checks); never raise.
"""

from __future__ import annotations

import ast
import difflib
import re
from pathlib import Path

# model weights: files a program loads and almost never writes (data files such as .xml / .pkl are often outputs)
RESOURCE = re.compile(r"^(?!/|~|[a-z]+://)[\w .()+-]+(?:/[\w .()+-]+)*/[\w .()+-]*\w\.(?:onnx|pt|pth|pb|tflite|caffemodel|prototxt|"
                      r"h5|keras|weights|safetensors|gguf)$", re.IGNORECASE)
WRITERS = re.compile(r"(?:^|_)(?:save|dump|export|write|to)(?:_|$)|^to[A-Z]|^save", re.IGNORECASE)
# what argparse can expand: "%%" and "%(name)s"; any other "%" of a help text raises when the help is printed
HELP_EXPANDED = re.compile(r"%(?:%|\([^)]*\)[#0\- +]*\d*(?:\.\d+)?[hlL]?[diouxXeEfFgGcrsa])")
BROAD = {"Exception", "BaseException"}
MAX_LISTED = 5


def _changed_lines(before: str | None, after: str) -> set[int] | None:
    """1-based lines of `after` written by this change (None = every line: a new file)."""
    if before is None:
        return None
    changed: set[int] = set()
    matcher = difflib.SequenceMatcher(a=before.splitlines(), b=after.splitlines(), autojunk=False)
    for tag, _, _, j1, j2 in matcher.get_opcodes():
        if tag in ("replace", "insert"):
            changed.update(range(j1 + 1, j2 + 1))
    return changed


def _call_name(node: ast.AST) -> str:
    func = getattr(node, "func", None)
    return getattr(func, "attr", None) or getattr(func, "id", None) or ""


def _loaded_literals(tree: ast.AST):
    """String constants used whole as a path: never a piece of a longer one (`base + "x.onnx"`, f-strings,
    os.path.join, Path / "x.onnx") nor the target of a save / export call."""
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
            continue
        parent = parents.get(node)
        if isinstance(parent, (ast.BinOp, ast.JoinedStr, ast.FormattedValue)):
            continue
        if isinstance(parent, ast.Call) and (_call_name(parent) == "join" or WRITERS.search(_call_name(parent))
                                             or len(parent.args) > 1 and _call_name(parent) in ("Path", "PurePath")):
            continue
        yield node


def missing_resources(tree: ast.AST, file: Path, root: Path | None) -> list[tuple[int, str]]:
    found = []
    for node in _loaded_literals(tree):
        if RESOURCE.match(node.value.strip()):
            name = node.value.strip()
            places = [file.parent / name] + ([root / name] if root is not None else [])
            if not any(place.exists() for place in places):
                found.append((node.lineno, name))
    return found


def _silent(body: list[ast.stmt]) -> bool:
    for statement in body:
        for node in ast.walk(statement):
            if isinstance(node, (ast.Raise, ast.Call, ast.Yield, ast.YieldFrom, ast.Await)):
                return False
            if isinstance(node, ast.Return) and node.value is not None and not isinstance(node.value, ast.Constant):
                return False
    return True


def silent_handlers(tree: ast.AST) -> list[int]:
    lines = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler):
            broad = node.type is None or (isinstance(node.type, ast.Name) and node.type.id in BROAD)
            # the error caught by name and then never looked at: `except Exception as e: faces = []` (a bare
            # `except Exception: pass` is usually a deliberate best effort, and is left alone)
            named_unused = bool(node.name) and not any(isinstance(n, ast.Name) and n.id == node.name
                                                       for statement in node.body for n in ast.walk(statement))
            if broad and named_unused and _silent(node.body):
                lines.append(node.lineno)
    return lines


def _imports_argparse(tree: ast.AST) -> bool:
    return any(isinstance(node, ast.Import) and any(alias.name == "argparse" for alias in node.names)
               or isinstance(node, ast.ImportFrom) and node.module == "argparse" for node in ast.walk(tree))


def help_formats(tree: ast.AST) -> list[tuple[int, str]]:
    """(line, the part that cannot be expanded) of each argparse help= / usage= text written as one plain string."""
    if not _imports_argparse(tree):
        return []
    found = []
    for node in ast.walk(tree):
        wanted = {"add_argument": "help", "add_parser": "usage", "ArgumentParser": "usage"}.get(
            _call_name(node)) if isinstance(node, ast.Call) else None
        for keyword in node.keywords if wanted else ():
            text = keyword.value.value if isinstance(keyword.value, ast.Constant) else None
            if keyword.arg == wanted and isinstance(text, str):
                rest = HELP_EXPANDED.sub("", text)
                if "%" in rest:
                    found.append((keyword.value.lineno, rest[rest.index("%"):][:12].split("]")[0].strip()))
    return sorted(found)


def smell_note(path: Path, before: str | None, after: str, root: Path | None) -> str:
    """"" or the WARNING block for the Python lines this write changed."""
    if path.suffix.lower() not in (".py", ".pyw"):
        return ""
    try:
        tree = ast.parse(after)
    except (SyntaxError, ValueError):
        return ""                                   # the diagnostics already report it
    changed = _changed_lines(before, after)
    keep = (lambda line: True) if changed is None else (lambda line: line in changed)
    notes = []
    for line, name in [item for item in missing_resources(tree, path, root) if keep(item[0])][:MAX_LISTED]:
        notes.append(f"  {path.name}:{line}: {name!r} does not exist (neither from the project nor from the file's "
                     "folder): the program will fail there; create or obtain the file, or use something that exists")
    for line in [line for line in silent_handlers(tree) if keep(line)][:MAX_LISTED]:
        notes.append(f"  {path.name}:{line}: a broad except hides every error and the program goes on as if nothing "
                     "happened: catch the specific exception, or log / re-raise it")
    for line, part in [item for item in help_formats(tree) if keep(item[0])][:MAX_LISTED]:
        notes.append(f"  {path.name}:{line}: argparse expands '%' in this text, so printing the help raises at {part!r}: "
                     "write %(default)s for the default value, %% for a percent sign")
    if not notes:
        return ""
    return "WARNING, problems a linter does not see:\n" + "\n".join(notes)


__all__ = ["help_formats", "missing_resources", "silent_handlers", "smell_note"]
