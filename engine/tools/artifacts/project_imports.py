"""
The imports of a code project's files, read with code and never guessed by a model: the parsing and resolving half
of the project map AppliCE (project_scan.py walks the folder and checks the access; kinds/projectmap.py draws it).

  python_imports(text)        [(module, level, names)]: every import statement (ast; a file that does not parse is
                              read line by line, its import lines only)
  js_imports(text)            [specifier]: import ... from, export ... from, import "x", import("x"), require("x")
  is_script(path, text)       a Python entry point: __main__.py, or `if __name__ == "__main__"`
  about(text, language)       the first line of the module's docstring or leading comment ("" when none)
  Resolver(paths)             the project's files by module name and path:
      .python(path, module, level, names)   ([internal paths], [external top names])
      .js(path, specifier)                  (internal path or None, external package or None)
  STDLIB, NODE_BUILTINS       names that are the language's own library, not a package
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import PurePosixPath

STDLIB = frozenset(getattr(sys, "stdlib_module_names", ())) | {"__future__"}
NODE_BUILTINS = frozenset("""assert buffer child_process cluster console constants crypto dgram dns domain events fs
http http2 https inspector module net os path perf_hooks process punycode querystring readline repl stream
string_decoder sys timers tls trace_events tty url util v8 vm wasi worker_threads zlib test""".split())
JS_EXTENSIONS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts")
SOURCE_ROOTS = ("src", "lib", "python", "source")
MAX_ABOUT = 140

_FROM = re.compile(r"""(?:^|[;}\s])(?:import|export)\s+(?:type\s+)?[^'"`;]*?\bfrom\s*['"]([^'"\n]+)['"]""")
_BARE = re.compile(r"""(?:^|[;}\s])import\s*['"]([^'"\n]+)['"]""")
_CALL = re.compile(r"""\b(?:import|require)\s*\(\s*['"]([^'"\n]+)['"]\s*\)""")
_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.S)
_LINE_COMMENT = re.compile(r"(?:^|(?<=\s))//[^\n]*")
_PY_IMPORT = re.compile(r"^\s*import\s+([\w.]+(?:\s*,\s*[\w.]+)*)")
_PY_FROM = re.compile(r"^\s*from\s+(\.*)([\w.]*)\s+import\s+\(?\s*([\w*][\w\s,*]*)")
_MAIN = re.compile(r"""^if\s+__name__\s*==\s*['"]__main__['"]\s*:""", re.M)
_LEADING = re.compile(r"""^\s*(?:#![^\n]*\n)?\s*(?:/\*\*?(.*?)\*/|((?://[^\n]*\n?)+))""", re.S)


# ----- reading ------------------------------------------------------------------------------------------------------

def python_imports(text: str) -> list[tuple[str, int, list[str]]]:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return _python_lines(text)
    found: list[tuple[str, int, list[str]]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found += [(alias.name, 0, []) for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            found.append((node.module or "", node.level or 0, [alias.name for alias in node.names]))
    return found


def _python_lines(text: str) -> list[tuple[str, int, list[str]]]:
    found: list[tuple[str, int, list[str]]] = []
    for line in text.splitlines():
        if (plain := _PY_IMPORT.match(line)):
            found += [(name.strip(), 0, []) for name in plain.group(1).split(",")]
        elif (dotted := _PY_FROM.match(line)):
            names = [name.split()[0] for name in dotted.group(3).split(",") if name.strip()]
            found.append((dotted.group(2), len(dotted.group(1)), names))
    return found


def js_imports(text: str) -> list[str]:
    plain = _LINE_COMMENT.sub("", _BLOCK_COMMENT.sub(" ", text))
    found = _FROM.findall(plain) + _BARE.findall(plain) + _CALL.findall(plain)
    return list(dict.fromkeys(item.strip() for item in found if item.strip()))


def is_script(path: str, text: str) -> bool:
    return PurePosixPath(path).name == "__main__.py" or bool(_MAIN.search(text))


def about(text: str, language: str) -> str:
    """The first sentence of the file's own description: a Python docstring, a leading /** */ or // comment."""
    if language == "python":
        try:
            doc = ast.get_docstring(ast.parse(text)) or ""
        except (SyntaxError, ValueError, RecursionError):
            doc = ""
    else:
        found = _LEADING.match(text)
        doc = ""
        if found:
            raw = found.group(1) if found.group(1) is not None else found.group(2) or ""
            doc = "\n".join(line.strip().lstrip("*/").strip() for line in raw.splitlines())
    lines = [line.strip() for line in doc.strip().splitlines() if line.strip() and not line.strip().startswith("@")]
    first = " ".join(lines[:2])
    cut = re.split(r"(?<=[.!?])\s", first, maxsplit=1)[0] if first else ""
    return (cut[:MAX_ABOUT - 1] + "…") if len(cut) > MAX_ABOUT else cut


# ----- resolving ----------------------------------------------------------------------------------------------------

def _package_name(specifier: str) -> str:
    parts = specifier.split("/")
    return "/".join(parts[:2]) if specifier.startswith("@") and len(parts) > 1 else parts[0]


class Resolver:
    """The project's files (posix paths relative to its folder) by Python module name and by path."""

    def __init__(self, paths: list[str]):
        self.paths = set(paths)
        python = [path for path in paths if path.endswith(".py")]
        packages = {str(PurePosixPath(path).parent) for path in python if path.endswith("/__init__.py")}
        roots = {""} | {name for name in SOURCE_ROOTS if any(path.startswith(name + "/") for path in python)}
        for package in packages:                       # the folder above a top-level package is a root too
            parent = str(PurePosixPath(package).parent)
            if parent not in packages:
                roots.add("" if parent == "." else parent)
        self.modules: dict[str, str] = {}
        for root in sorted(roots, key=lambda item: (item.count("/"), item)):
            for path in sorted(python):
                if root and not path.startswith(root + "/"):
                    continue
                parts = list(PurePosixPath(path[len(root) + 1:] if root else path).with_suffix("").parts)
                if parts and parts[-1] == "__init__":
                    parts = parts[:-1]
                if parts and all(part.isidentifier() for part in parts):
                    self.modules.setdefault(".".join(parts), path)

    def _module_file(self, dotted: str) -> str | None:
        return self.modules.get(dotted)

    def _relative_file(self, folder: PurePosixPath, parts: list[str]) -> str | None:
        base = folder.joinpath(*parts) if parts else folder
        for candidate in (f"{base}.py", f"{base}/__init__.py"):
            candidate = candidate[2:] if candidate.startswith("./") else candidate
            if candidate in self.paths:
                return candidate
        return None

    def python(self, path: str, module: str, level: int, names: list[str]) -> tuple[list[str], list[str]]:
        """(the project files this import statement reads, the outside top-level names it reads)."""
        parts = [part for part in module.split(".") if part]
        if level:
            folder = PurePosixPath(path).parent
            for _ in range(level - 1):
                folder = folder.parent
            hits = [hit for name in names if name != "*"
                    for hit in [self._relative_file(folder, parts + [name])] if hit]
            if not hits and (own := self._relative_file(folder, parts)):
                hits = [own]
            return list(dict.fromkeys(hit for hit in hits if hit != path)), []
        if not parts:
            return [], []
        hits = [hit for name in names if name != "*" for hit in [self._module_file(".".join(parts + [name]))] if hit]
        if not hits:
            for size in range(len(parts), 0, -1):
                if (hit := self._module_file(".".join(parts[:size]))):
                    hits = [hit]
                    break
        if hits:
            return list(dict.fromkeys(hit for hit in hits if hit != path)), []
        return [], [parts[0]]

    def js(self, path: str, specifier: str) -> tuple[str | None, str | None]:
        """(the project file a JS / TS import names, or the package it names); (None, None) for an asset or a URL."""
        clean = specifier.split("?")[0].split("#")[0]
        if re.match(r"^[a-z]+:", clean) and not clean.startswith("node:"):
            return None, None                                      # https:, data:...
        if clean.startswith("node:"):
            return None, clean
        if clean.startswith((".", "/", "@/", "~/")):
            if clean.startswith(("@/", "~/")):
                base = PurePosixPath("src" if any(item.startswith("src/") for item in self.paths) else ".") / clean[2:]
            elif clean.startswith("/"):
                base = PurePosixPath(clean.lstrip("/"))
            else:
                base = PurePosixPath(path).parent / clean
            target = _normal(str(base))
            stem = re.sub(r"\.(c|m)?jsx?$", "", target)
            for candidate in [target] + [stem + ext for ext in JS_EXTENSIONS] + [target + "/index" + ext
                                                                                  for ext in JS_EXTENSIONS]:
                if candidate in self.paths and candidate != path:
                    return candidate, None
            return None, None
        return None, _package_name(clean)


def _normal(path: str) -> str:
    """'a/./b/../c' -> 'a/c' (a path that climbs out of the project keeps its '..')."""
    out: list[str] = []
    for part in path.split("/"):
        if part in ("", "."):
            continue
        if part == ".." and out and out[-1] != "..":
            out.pop()
        else:
            out.append(part)
    return "/".join(out)


def is_std(name: str, language: str) -> bool:
    return name in STDLIB if language == "python" else name.removeprefix("node:") in NODE_BUILTINS


__all__ = ["NODE_BUILTINS", "STDLIB", "Resolver", "about", "is_script", "is_std", "js_imports", "python_imports"]
