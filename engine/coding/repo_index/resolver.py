"""
Resolution helpers of the repository index: import specifiers -> project files, test files -> the code they test
(naming conventions), file paths -> module names.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import PurePosixPath

JS_EXTENSIONS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts")
MAX_GO_PACKAGE_FILES = 30


def _normalize(parts: list[str]) -> str:
    stack: list[str] = []
    for part in parts:
        if part in ("", "."):
            continue
        if part == "..":
            if stack:
                stack.pop()
            continue
        stack.append(part)
    return "/".join(stack)


# --------------------------------------------------------------------------- #
# Test files
# --------------------------------------------------------------------------- #

TEST_DIRS = {"tests", "test", "__tests__", "spec", "specs", "testing"}


@lru_cache(maxsize=32768)                      # pure, asked for every file of the project at every turn
def classify_test_file(path: str) -> tuple[bool, str]:
    """(is a test file, stem of the file it tests by naming convention or "")."""
    pure = PurePosixPath(path)
    name, suffix = pure.name, pure.suffix.lower()
    stem = name[: -len(pure.suffix)] if pure.suffix else name
    parts = set(pure.parts[:-1])
    if suffix in (".py", ".pyi"):
        if name == "conftest.py":
            return True, ""
        if stem.startswith("test_"):
            return True, stem[5:]
        if stem.endswith("_test"):
            return True, stem[:-5]
        if stem.startswith("tests_"):
            return True, stem[6:]
        if stem in ("test", "tests") or re.match(r"test[A-Z0-9]", stem):   # Django tests.py, testFoo.py
            return True, ""
        return False, ""                                   # testimonials.py, testing_utils.py: ordinary modules
    if suffix in JS_EXTENSIONS:
        match = re.match(r"^(.*)\.(test|spec|e2e)$", stem)
        if match:
            return True, match.group(1)
        return ("__tests__" in parts), (stem if "__tests__" in parts else "")
    if suffix == ".go":
        return (stem.endswith("_test"), stem[:-5] if stem.endswith("_test") else "")
    if suffix == ".rs":
        return ("tests" in parts or stem.endswith("_test") or stem == "tests"), (stem[:-5] if stem.endswith("_test") else "")
    if suffix in (".java", ".kt", ".kts", ".cs", ".php", ".swift"):
        for marker in ("Tests", "Test", "Spec", "IT"):
            if stem.endswith(marker) and len(stem) > len(marker):
                return True, stem[: -len(marker)]
        in_test_dir = bool(parts & TEST_DIRS) or "src/test" in path
        return in_test_dir, ""
    if suffix == ".rb":
        if stem.endswith("_spec"):
            return True, stem[:-5]
        if stem.endswith("_test"):
            return True, stem[:-5]
        if stem.startswith("test_"):
            return True, stem[5:]
        return bool(parts & {"spec", "test"}), ""
    if suffix in (".c", ".cc", ".cpp", ".cxx", ".h", ".hpp"):
        for prefix, cut in (("test_", 5),):
            if stem.startswith(prefix):
                return True, stem[cut:]
        for ending in ("_test", "_unittest", "_tests"):
            if stem.endswith(ending):
                return True, stem[: -len(ending)]
        return bool(parts & TEST_DIRS), ""
    return False, ""


# --------------------------------------------------------------------------- #
# Import resolution
# --------------------------------------------------------------------------- #

class PathTable:
    """Lookup tables over the indexed paths for import resolution."""

    def __init__(self, paths: list[str], go_module: str = ""):
        self.paths = set(paths)
        self.go_module = go_module
        self.py_modules: dict[str, list[str]] = {}
        self.by_tail: dict[str, list[str]] = {}          # trailing components without extension -> paths
        self.by_tail_ext: dict[str, list[str]] = {}      # trailing components with extension -> paths
        self.by_dir: dict[str, list[str]] = {}
        for path in paths:
            pure = PurePosixPath(path)
            no_ext = str(pure.with_suffix("")) if pure.suffix else path
            parts = no_ext.split("/")
            ext_parts = path.split("/")
            self.by_dir.setdefault(str(pure.parent) if str(pure.parent) != "." else "", []).append(path)
            for start in range(len(parts)):
                self.by_tail.setdefault("/".join(parts[start:]).lower(), []).append(path)
                self.by_tail_ext.setdefault("/".join(ext_parts[start:]), []).append(path)
            if pure.suffix in (".py", ".pyi"):
                module_parts = parts[:-1] if parts[-1] == "__init__" else parts
                for start in range(len(module_parts)):
                    self.py_modules.setdefault(".".join(module_parts[start:]), []).append(path)

    @staticmethod
    def _closest(importer: str, candidates: list[str]) -> list[str]:
        if len(candidates) <= 1:
            return candidates

        def shared(path: str) -> int:
            a, b = importer.split("/"), path.split("/")
            count = 0
            for x, y in zip(a, b):
                if x != y:
                    break
                count += 1
            return count

        best = max(shared(c) for c in candidates)
        top = sorted(c for c in candidates if shared(c) == best)
        return top[:1] if len(top) == 1 else top[:3]

    def resolve(self, language: str, importer: str, module: str, name: str = "", level: int = 0) -> list[str]:
        """Project files an import refers to (empty: external / not found)."""
        try:
            if language == "python":
                return self._python(importer, module, name, level)
            if language in ("javascript", "typescript", "tsx"):
                return self._js(importer, module)
            if language == "go":
                return self._go(module)
            if language == "rust":
                return self._rust(importer, module, name)
            if language in ("java", "kotlin"):
                return self._dotted(importer, module, name)
            if language in ("c", "cpp"):
                return self._include(importer, module)
            if language == "php":
                return self._php(importer, module, name)
            if language == "ruby":
                return self._ruby(importer, module)
        except (ValueError, IndexError):
            return []
        return []

    def _python(self, importer: str, module: str, name: str, level: int) -> list[str]:
        if level:
            package = importer.split("/")[:-1]
            if level - 1 > len(package):
                return []
            base = package[: len(package) - (level - 1)]
            dotted = [*base, *(module.split(".") if module else [])]
            for parts in ([*dotted, name] if name and name != "*" else None, dotted):
                if not parts:
                    continue
                joined = "/".join(parts)
                for candidate in (f"{joined}.py", f"{joined}/__init__.py", f"{joined}.pyi"):
                    if candidate in self.paths:
                        return [candidate]
            return []
        for dotted in ([f"{module}.{name}"] if name and name != "*" and module else []) + ([module] if module else []):
            parts = dotted.split(".")
            for cut in range(len(parts), 0, -1):
                found = self.py_modules.get(".".join(parts[:cut]))
                if found:
                    return self._closest(importer, [f for f in found if f != importer])
        return []

    def _js(self, importer: str, module: str) -> list[str]:
        if module.startswith("."):
            base = _normalize([*importer.split("/")[:-1], *module.split("/")])
        elif module.startswith(("@/", "~/")):
            base = _normalize(["src", *module[2:].split("/")])
            if not any(base + e in self.paths for e in ("", *JS_EXTENSIONS)):
                base = _normalize(module[2:].split("/"))
        else:
            return []
        candidates = [base] + [base + e for e in JS_EXTENSIONS] + [f"{base}/index{e}" for e in JS_EXTENSIONS]
        if PurePosixPath(base).suffix in (".js", ".mjs", ".cjs", ".jsx"):
            stem = str(PurePosixPath(base).with_suffix(""))
            candidates += [stem + e for e in (".ts", ".tsx", ".mts", ".cts")]
        for candidate in candidates:
            if candidate in self.paths:
                return [candidate]
        return []

    def _go(self, module: str) -> list[str]:
        if self.go_module and (module == self.go_module or module.startswith(self.go_module + "/")):
            folder = module[len(self.go_module):].strip("/")
        else:
            folder = ""
            for directory in self.by_dir:                   # vendored-style / GOPATH layout: match by suffix
                if directory and module.endswith("/" + directory) or directory == module:
                    folder = directory
                    break
            if not folder:
                return []
        files = [f for f in self.by_dir.get(folder, []) if f.endswith(".go") and not f.endswith("_test.go")]
        return sorted(files)[:MAX_GO_PACKAGE_FILES]

    def _rust(self, importer: str, module: str, name: str) -> list[str]:
        parts = module.split("::")
        directory = importer.split("/")[:-1]
        stem = PurePosixPath(importer).stem
        if parts[0] == "self":
            base = directory if stem in ("mod", "lib", "main") else [*directory, stem]
            parts = parts[1:]
        elif parts[0] == "super":
            base = directory[:-1] if stem in ("mod", "lib", "main") else directory
            parts = parts[1:]
        elif parts[0] == "crate":
            src = next((i for i in range(len(directory) - 1, -1, -1) if directory[i] == "src"), None)
            base = directory[: src + 1] if src is not None else ["src"]
            parts = parts[1:]
        else:
            return []
        for tail in ([*parts, name] if name and name not in ("*", "self") else None, parts, parts[:-1] if len(parts) > 1 else None):
            if not tail:
                continue
            joined = _normalize([*base, *tail])
            for candidate in (f"{joined}.rs", f"{joined}/mod.rs"):
                if candidate in self.paths:
                    return [candidate]
        return []

    def _tail_lookup(self, importer: str, tail: str) -> list[str]:
        found = self.by_tail.get(tail.lower())
        return self._closest(importer, [f for f in found if f != importer]) if found else []

    def _dotted(self, importer: str, module: str, name: str) -> list[str]:
        for dotted in ([f"{module}.{name}"] if name and name != "*" else []) + [module]:
            found = self._tail_lookup(importer, dotted.replace(".", "/"))
            if found:
                return found[:1]
        return []

    def _include(self, importer: str, module: str) -> list[str]:
        relative = _normalize([*importer.split("/")[:-1], *module.split("/")])
        if relative in self.paths:
            return [relative]
        found = self.by_tail_ext.get(module)
        return self._closest(importer, found)[:1] if found else []

    def _php(self, importer: str, module: str, name: str) -> list[str]:
        if module.endswith(".php"):
            relative = _normalize([*importer.split("/")[:-1], *module.lstrip("/").split("/")])
            if relative in self.paths:
                return [relative]
            found = self.by_tail_ext.get(module.lstrip("./"))
            return self._closest(importer, found)[:1] if found else []
        parts = [p for p in module.replace("\\", "/").split("/") if p] + ([name] if name else [])
        for start in range(len(parts)):
            found = self._tail_lookup(importer, "/".join(parts[start:]))
            if found and (start < len(parts) - 1 or len(found) == 1):
                return found[:1]
        return []

    def _ruby(self, importer: str, module: str) -> list[str]:
        if module.startswith("."):
            relative = _normalize([*importer.split("/")[:-1], *module.split("/")])
            for candidate in (relative, f"{relative}.rb"):
                if candidate in self.paths:
                    return [candidate]
            return []
        for candidate in (f"lib/{module}.rb", f"{module}.rb"):
            if candidate in self.paths:
                return [candidate]
        found = self._tail_lookup(importer, module)
        return found[:1]


def module_name(path: str) -> str:
    """Dotted module-ish name of a file for display ("pkg/utils.py" -> "pkg.utils", "src/a.ts" -> "src/a")."""
    pure = PurePosixPath(path)
    if pure.suffix in (".py", ".pyi"):
        parts = list(pure.with_suffix("").parts)
        if parts and parts[-1] == "__init__":
            parts = parts[:-1]
        return ".".join(parts)
    return str(pure.with_suffix(""))


_CHUNKS = re.compile(r"[_\W]+")
_WORDS = re.compile(r"[A-Z]+(?=[A-Z][a-z]|\d|\b)|[A-Z]?[a-z]+|[A-Z]+|\d+")


def split_identifier(name: str) -> list[str]:
    """'parseHTTPResponse_v2' -> ['parse', 'http', 'response', 'v2']."""
    words: list[str] = []
    for chunk in _CHUNKS.split(name):
        words += [w.lower() for w in _WORDS.findall(chunk)]
    return [w for w in words if w]
