"""
Machine-checked constraints of the user's request: imports, dependencies, new files, protected files.

engine/agents/modes/requirements.py checks scope / protected / keep_api / tests at TURN END. Small models forget a
constraint a few steps after reading it ("standard library only" -> `import requests` at step 6), so the ones that
can be checked on a single edit are checked AT EDIT TIME too, and the warning is appended to the edit result while
the model can still undo it:

  stdlib_only          "only the standard library", "no external libraries"      -> new imports that are neither
                                                                                    stdlib nor project-local
  no_new_dependencies  "don't add dependencies"                                  -> new imports of packages the
                                                                                    project did not use / declare,
                                                                                    manifest entries added
  no_new_files         "don't create new files"                                  -> changed files with no original
  protected            (requirements.py PROTECTED items)                          -> edits of those files

    kinds = detect_constraints(request)                     # ["stdlib_only", ...]
    warning = edit_time_warning(kinds, path, before, after, root)        # "" when nothing is violated
    problems = turn_end_violations(kinds, changes, root)    # changes: [(path, original text | None), ...]
    warning = protected_edit_warning(protected_paths_of(requirements), path, root)

Imports: Python through ast (regex fallback on a syntax error), JavaScript / TypeScript through import / require
regexes. Standard library: sys.stdlib_module_names (Python), the Node builtin list ("node:" prefix included).
Project-local: a module / package / file of the project with that top-level name, relative imports, path imports.
Deterministic, bounded (files and characters), never raises: a check that cannot run returns nothing.

The patterns below are multilingual user-facing data (what users write); matching is on lower-cased text.
"""

from __future__ import annotations

import ast
import json
import logging
import re
import sys
from pathlib import Path
from typing import Any, Callable, Iterable

logger = logging.getLogger(__name__)

STDLIB_ONLY, NO_NEW_DEPENDENCIES, NO_NEW_FILES = "stdlib_only", "no_new_dependencies", "no_new_files"
CONSTRAINT_KINDS = (STDLIB_ONLY, NO_NEW_DEPENDENCIES, NO_NEW_FILES)

MAX_SCAN_FILES = 400                   # project files read to learn the imports already in use
MAX_FILE_CHARS = 400_000
SKIPPED_DIRS = {"node_modules", ".git", ".venv", "venv", "env", "__pycache__", "dist", "build", "target", "vendor",
                ".next", ".nuxt", ".tox", ".mypy_cache", ".ruff_cache", "site-packages"}
PY_SUFFIXES = {".py", ".pyw", ".pyi"}
JS_SUFFIXES = {".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".mts", ".cts", ".vue", ".svelte"}

# Precision first: a detected constraint becomes a blocking turn-end violation, so only explicit wording counts.
# "pure Python" (= no C extensions), "vanilla JS" (= no framework), "without additional libraries" (= no NEW
# dependency, the project's own are fine) are NOT "standard library only"; the gaps between the words are words
# that keep the meaning ("don't use any external libraries"), never free text ("no need to mock external modules").
STDLIB_ONLY_PATTERN = re.compile(
    r"\b(only|just|solely)\s+(?:use\s+|uses\s+|using\s+)?(?:the\s+)?(?:python\s+)?standard\s+(library|lib)\b"
    r"|\buse\s+(?:only|just)\s+(?:the\s+)?(?:python\s+)?standard\s+(library|lib)\b"
    r"|\bstd ?lib(rary)? only\b|\bstandard[- ]library[- ]only\b"
    r"|\b(no|without|don'?t use|do not use|avoid|never use)\s+(?:using\s+)?(?:any\s+)?(external|third[- ]party|"
    r"non[- ]standard)\s+(?:python\s+|js\s+|javascript\s+|npm\s+|pip\s+)?(libraries|library|libs?|packages?|"
    r"modules?|dependenc\w*)\b"
    r"|\bno (npm|pip) packages?\b"
    r"|\b(solo|soltanto|unicamente) (la |le )?librerie? standard\b|\bsolo (la )?(stdlib|libreria standard)\b"
    r"|\bsenza (usare )?(librerie|pacchetti|moduli|dipendenze) (esterne|esterni|di terze parti)\b|\blibreria standard soltanto\b"
    r"|\bnur (die )?standardbibliothek\b|\bohne externe (bibliotheken|pakete|abhängigkeiten)\b"
    r"|\bsans (bibliothèques?|librairies?|dépendances?|paquets?) externes?\b|\buniquement la bibliothèque standard\b"
    r"|\bseulement la bibliothèque standard\b"
    r"|\bsin (librerías|bibliotecas|dependencias|paquetes) externas?\b|\bsolo (la )?biblioteca est[aá]ndar\b"
    r"|\bapenas (a )?biblioteca padr[aã]o\b|\bsem (bibliotecas|depend[eê]ncias|pacotes) externas?\b"
    r"|только стандартн\w* библиотек\w*|без (внешних|сторонних) (библиотек|зависимостей|пакетов)"
    r"|只(用|使用)标准库|仅(用|使用)标准库|不(要)?(用|使用)第三方库|不使用外部库"
    r"|標準ライブラリ(のみ|だけ)|外部ライブラリ(を使わない|なし|は使わない)")
NO_NEW_DEPENDENCIES_PATTERN = re.compile(
    r"\b(don'?t|do not|never|without|no need to)\s+(add|adding|introduce|introducing|install|installing)\s+"
    r"(?:any\s+|new\s+|more\s+|extra\s+|additional\s+|other\s+|external\s+|third[- ]party\s+)*"
    r"(dependenc\w*|packages?|libraries|requirements?)\b"
    r"|\bno (new|extra|additional) (dependenc\w*|packages?|libraries)\b"
    r"|\b(without|don'?t use|do not use|avoid)\s+(?:any\s+)?(new|extra|additional) (dependenc\w*|packages?|libraries|modules)\b"
    r"|\b(non|senza)\s+(aggiungere|introdurre|installare)\s+(?:(?:nuove|altre|ulteriori|alcuna|nessuna)\s+)*"
    r"(dipendenz\w*|pacchett\w*|librerie)\b"
    r"|\bnessuna nuova dipendenza\b|\bniente nuove dipendenze\b"
    r"|\bkeine neuen (abhängigkeiten|pakete|bibliotheken)\b|\b(füge|installiere)\s+keine\s+(neuen\s+)?(abhängigkeiten|pakete)\b"
    r"|\bn'ajoute (pas|aucune?)\s+(?:de\s+|d')?(?:nouvelles?\s+)?(dépendances?|paquets?|bibliothèques?)\b"
    r"|\baucune nouvelle dépendance\b"
    r"|\bno (añadas|agregues|instales)\s+(?:nuevas?\s+|más\s+)?(dependencias|paquetes|librerías)\b|\bsin nuevas dependencias\b"
    r"|\bn[aã]o (adicione|instale)\s+(?:novas?\s+)?(depend[eê]ncias|pacotes|bibliotecas)\b|\bsem novas depend[eê]ncias\b"
    r"|не добавля\w*\s+(?:нов\w*\s+)?(зависимост\w*|пакет\w*|библиотек\w*)|без новых зависимостей"
    r"|不要?(添加|增加|引入)(新的?)?(依赖|包|库)|新しい依存(関係)?を(追加しない|追加しないで)|依存(関係)?を追加しない")
NO_NEW_FILES_PATTERN = re.compile(
    r"\b(don'?t|do not|never|without)\s+(create|creating|add|adding|make|making)\s+"
    r"(?:any\s+|new\s+|other\s+|extra\s+|additional\s+|more\s+|separate\s+)*files?\b"
    r"|\bno (new|extra|additional) files?\b|\b(in|within) (the )?(existing|same) files? only\b"
    r"|\b(non|senza)\s+(creare|aggiungere)\s+(?:(?:nuovi|altri|ulteriori|alcun|nessun)\s+)*file\b|\bnessun nuovo file\b"
    r"|\bkeine neuen dateien\b|\b(erstelle|lege)\s+keine\s+(neuen\s+)?dateien\b"
    r"|\bne crée (pas|aucun)\s+(?:de\s+|d')?(?:nouveaux?\s+|autres?\s+)?fichiers?\b|\baucun nouveau fichier\b"
    r"|\bno (crees|agregues|añadas)\s+(?:nuevos?\s+|otros?\s+|más\s+)?archivos?\b|\bsin (crear )?nuevos archivos\b"
    r"|\bn[aã]o crie\s+(?:novos?\s+|outros?\s+)?arquivos?\b|\bsem novos arquivos\b"
    r"|не созда\w*\s+(?:нов\w*\s+|других\s+)?файл\w*|不要?(创建|新建)(新)?文件|新しいファイルを作(らない|成しない)")

NODE_BUILTINS = frozenset({
    "assert", "async_hooks", "buffer", "child_process", "cluster", "console", "constants", "crypto", "dgram",
    "diagnostics_channel", "dns", "domain", "events", "fs", "http", "http2", "https", "inspector", "module", "net",
    "os", "path", "perf_hooks", "process", "punycode", "querystring", "readline", "repl", "stream", "string_decoder",
    "sys", "timers", "tls", "trace_events", "tty", "url", "util", "v8", "vm", "wasi", "worker_threads", "zlib",
    "test", "sqlite", "sea"})
PY_IMPORT_FALLBACK = re.compile(r"^\s*(?:from\s+([\w.]+)\s+import|import\s+([\w.]+(?:\s*,\s*[\w.]+)*))", re.MULTILINE)
JS_IMPORT = re.compile(
    r"""(?:^|[;\s])import\s+(?:type\s+)?(?:[\w*{}\s,$]+\s+from\s+)?["']([^"'\n]+)["']"""
    r"""|\bexport\s+(?:\*|\{[^}]*\})\s+from\s+["']([^"'\n]+)["']"""
    r"""|\brequire\s*\(\s*["']([^"'\n]+)["']\s*\)|\bimport\s*\(\s*["']([^"'\n]+)["']\s*\)""", re.MULTILINE)
# common import name -> distribution name differences (for the manifest check)
PY_DISTRIBUTION = {"yaml": "pyyaml", "PIL": "pillow", "cv2": "opencv-python", "sklearn": "scikit-learn",
                   "bs4": "beautifulsoup4", "dateutil": "python-dateutil", "dotenv": "python-dotenv",
                   "jwt": "pyjwt", "serial": "pyserial", "Crypto": "pycryptodome", "magic": "python-magic",
                   "attr": "attrs", "google": "google-api-core", "docx": "python-docx", "pptx": "python-pptx",
                   "fitz": "pymupdf", "zmq": "pyzmq", "usb": "pyusb", "OpenSSL": "pyopenssl"}


# --------------------------------------------------------------------------- #
# Detection
# --------------------------------------------------------------------------- #

def detect_constraints(request: str) -> list[str]:
    """Constraint kinds stated in the user's request (in CONSTRAINT_KINDS order)."""
    try:
        text = (request or "").lower()
        if "```" in text:
            text = re.sub(r"```.*?(```|\Z)", " ", text, flags=re.DOTALL)
        found = []
        if STDLIB_ONLY_PATTERN.search(text):
            found.append(STDLIB_ONLY)
        if NO_NEW_DEPENDENCIES_PATTERN.search(text):
            found.append(NO_NEW_DEPENDENCIES)
        if NO_NEW_FILES_PATTERN.search(text):
            found.append(NO_NEW_FILES)
        return found
    except Exception as exc:
        logger.debug("Constraint detection failed: %s", exc)
        return []


# --------------------------------------------------------------------------- #
# Imports
# --------------------------------------------------------------------------- #

def language_of(path: Path | str) -> str:
    suffix = Path(str(path)).suffix.lower()
    return "python" if suffix in PY_SUFFIXES else "javascript" if suffix in JS_SUFFIXES else ""


def python_imports(text: str) -> set[str]:
    """Top-level names of the absolute imports (relative imports are project-local and skipped)."""
    names: set[str] = set()
    try:
        tree = ast.parse(text or "")
    except (SyntaxError, ValueError):
        for match in PY_IMPORT_FALLBACK.finditer(text or ""):
            if match.group(1):
                if not match.group(1).startswith("."):
                    names.add(match.group(1).split(".")[0])
            else:
                names.update(part.strip().split(".")[0] for part in match.group(2).split(",") if part.strip())
        return names
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
            names.add(node.module.split(".")[0])
    return names


def js_package(specifier: str) -> str | None:
    """Package name of an import specifier; None for relative / absolute / URL imports."""
    spec = specifier.strip()
    if not spec or spec.startswith((".", "/", "~/", "http:", "https:", "data:", "file:", "#")):
        return None
    if spec.startswith("node:"):
        return spec
    parts = spec.split("/")
    return "/".join(parts[:2]) if spec.startswith("@") and len(parts) > 1 else parts[0]


def js_imports(text: str) -> set[str]:
    names = set()
    for match in JS_IMPORT.finditer(text or ""):
        package = js_package(next(group for group in match.groups() if group))
        if package:
            names.add(package)
    return names


def imports_of(path: Path | str, text: str | None) -> set[str]:
    language = language_of(path)
    if not text or not language:
        return set()
    text = text[:MAX_FILE_CHARS]
    return python_imports(text) if language == "python" else js_imports(text)


def is_stdlib(name: str, language: str) -> bool:
    if language == "python":
        stdlib = getattr(sys, "stdlib_module_names", None) or frozenset(sys.builtin_module_names)
        return name in stdlib or name == "__future__"
    if name.startswith("node:"):
        return True
    return name.split("/")[0] in NODE_BUILTINS


def _python_local_names(root: Path) -> set[str]:
    names = set()
    for base in (root, root / "src", root / "lib"):
        try:
            for child in base.iterdir():
                if child.name in SKIPPED_DIRS or child.name.startswith("."):
                    continue
                if child.is_dir() and (any(child.glob("*.py")) or (child / "__init__.py").exists()):
                    names.add(child.name)
                elif child.suffix in (".py", ".pyi", ".so", ".pyd"):
                    names.add(child.name.split(".")[0])
        except OSError:
            continue
    return names


def is_local(name: str, language: str, root: Path, path: Path | None = None) -> bool:
    """A module / package of the project (top-level, src/ layout, or next to the edited file)."""
    root = Path(root)
    if language == "python":
        if name in _python_local_names(root):
            return True
        folder = Path(path).parent if path is not None else None
        return bool(folder and ((folder / f"{name}.py").exists() or (folder / name).is_dir()))
    for manifest, read in (("package.json", lambda data: [data.get("name")]),
                           ("tsconfig.json", lambda data: list((data.get("compilerOptions") or {}).get("paths") or {}))):
        try:
            data = json.loads((root / manifest).read_text(encoding="utf-8")) if (root / manifest).is_file() else {}
            for alias in read(data if isinstance(data, dict) else {}):
                prefix = str(alias or "").rstrip("*").rstrip("/")
                if prefix and (name == prefix or name.startswith(prefix + "/") or prefix.startswith(name + "/")):
                    return True
        except (OSError, ValueError, AttributeError, TypeError):
            continue
    return False


def added_imports(path: Path | str, before: str | None, after: str | None) -> set[str]:
    return imports_of(path, after) - imports_of(path, before)


def _third_party(names: Iterable[str], language: str, root: Path, path: Path | None) -> list[str]:
    return sorted(name for name in names if not is_stdlib(name, language) and not is_local(name, language, root, path))


# --------------------------------------------------------------------------- #
# Project knowledge (imports already used, declared dependencies)
# --------------------------------------------------------------------------- #

def _project_files(root: Path, suffixes: set[str]) -> list[Path]:
    found: list[Path] = []
    stack = [Path(root)]
    while stack and len(found) < MAX_SCAN_FILES:
        folder = stack.pop()
        try:
            children = sorted(folder.iterdir())
        except OSError:
            continue
        for child in children:
            if child.is_dir():
                if child.name not in SKIPPED_DIRS and not child.name.startswith("."):
                    stack.append(child)
            elif child.suffix.lower() in suffixes:
                found.append(child)
                if len(found) >= MAX_SCAN_FILES:
                    break
    return found


def project_imports(root: Path, language: str, skip: dict[Path, str | None] | None = None) -> set[str]:
    """Imports already used in the project before the turn (`skip`: changed files -> their ORIGINAL text)."""
    skip = {Path(p).resolve(): text for p, text in (skip or {}).items()}
    suffixes = PY_SUFFIXES if language == "python" else JS_SUFFIXES
    names: set[str] = set()
    for file in _project_files(Path(root), suffixes):
        resolved = file.resolve()
        if resolved in skip:
            text = skip[resolved]
        else:
            try:
                text = file.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
        names |= imports_of(file, text)
    for original_path, text in skip.items():
        if language_of(original_path) == language:
            names |= imports_of(original_path, text)
    return names


def _normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def declared_dependencies(root: Path, originals: dict[str, str | None] | None = None) -> set[str]:
    """Normalized names declared in the project's manifests (originals: relative manifest -> text before the turn)."""
    from engine.coding.verification.security_gate import is_manifest, parse_dependencies

    originals = originals or {}
    names: set[str] = set()
    root = Path(root)
    try:
        candidates = [p for p in root.iterdir() if p.is_file() and is_manifest(p.name)]
    except OSError:
        candidates = []
    for path in candidates:
        relative = path.name
        if relative in originals:
            text = originals[relative]
        else:
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
        if text:
            names |= {_normalize(name) for _, name in parse_dependencies(relative, text)}
    return names


def _declared(name: str, language: str, declared: set[str]) -> bool:
    if language == "python":
        return _normalize(name) in declared or _normalize(PY_DISTRIBUTION.get(name, name)) in declared
    return _normalize(name) in declared


def manifest_additions(relative: str, before: str | None, after: str | None) -> list[str]:
    """Dependency entries added to a manifest (version changes of existing entries are not additions)."""
    from engine.coding.verification.security_gate import is_manifest, parse_dependencies

    if not is_manifest(relative) or not after:
        return []
    old = {name for _, name in (parse_dependencies(relative, before) if before else {})}
    return sorted(name for _, name in parse_dependencies(relative, after) if name not in old)


# --------------------------------------------------------------------------- #
# Checks
# --------------------------------------------------------------------------- #

def _relative(path: Path | str, root: Path) -> str:
    try:
        return str(Path(path).resolve().relative_to(Path(root).resolve()))
    except (ValueError, OSError):
        return str(path)


def _names(items: list[str], limit: int = 5) -> str:
    return ", ".join(items[:limit]) + (f" (+{len(items) - limit})" if len(items) > limit else "")


def _edit_problems(constraints: list[str], path: Path, before: str | None, after: str | None, root: Path,
                   used: "Callable[[str], set[str]] | None", declared: set[str] | None) -> list[str]:
    """used(language): imports already in the project (computed only when a new third-party import needs it)."""
    problems: list[str] = []
    relative = _relative(path, root)
    language = language_of(path)
    if NO_NEW_FILES in constraints and before is None and after is not None:
        problems.append(f"{relative} is a new file, but the user asked not to create new files: put the code in an "
                        "existing file.")
    if language and (STDLIB_ONLY in constraints or NO_NEW_DEPENDENCIES in constraints):
        new = _third_party(added_imports(path, before, after), language, root, path)
        if STDLIB_ONLY in constraints and new:
            library = "the standard library" if language == "python" else "the Node.js built-in modules"
            problems.append(f"{relative} imports {_names(new)}, but the user asked for {library} only: use "
                            f"{library} instead.")
        elif NO_NEW_DEPENDENCIES in constraints and new:
            known = used(language) if used is not None else project_imports(root, language, {path: before})
            declared = declared if declared is not None else declared_dependencies(root)
            fresh = [name for name in new if name not in known and not _declared(name, language, declared)]
            if fresh:
                problems.append(f"{relative} imports {_names(fresh)}, a new dependency of the project, but the user "
                                "asked not to add dependencies: use what the project already uses.")
    if NO_NEW_DEPENDENCIES in constraints or STDLIB_ONLY in constraints:
        added = manifest_additions(relative, before, after)
        if added:
            problems.append(f"{relative} adds the dependencies {_names(added)}, but the user asked "
                            f"{'for the standard library only' if STDLIB_ONLY in constraints else 'not to add dependencies'}.")
    return problems


def edit_time_warning(constraints: list[str], path: Path | str, before: str | None, after: str | None,
                      root: Path | str) -> str:
    """Warning to append to an edit result when the edit violates a detected constraint ("" = fine)."""
    if not constraints:
        return ""
    try:
        problems = _edit_problems(list(constraints), Path(path), before, after, Path(root), None, None)
    except Exception as exc:
        logger.debug("Edit-time constraint check failed: %s", exc)
        return ""
    return "\n".join(f"[Constraint] {problem}" for problem in problems)


def turn_end_violations(constraints: list[str], changes: Iterable[tuple[Path | str, str | None]],
                        root: Path | str) -> list[str]:
    """
    Violations of the detected constraints by the turn's changes ((path, original text | None) pairs, the shape
    of CheckpointStore.turn_changes). The current text is read from disk; deleted files are skipped.
    """
    if not constraints:
        return []
    try:
        root = Path(root)
        pairs = []
        for path, original in changes or []:
            path = Path(path)
            if not path.is_absolute():
                path = root / path
            try:
                current = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else None
            except OSError:
                current = None
            if current is None or current == original:
                continue
            pairs.append((path, original, current))
        originals = {path: original for path, original, _ in pairs}
        manifest_originals = {_relative(path, root): original for path, original, _ in pairs}
        cache: dict[str, set[str]] = {}

        def used(language: str) -> set[str]:          # a project-wide scan, only when an import needs it
            if language not in cache:
                cache[language] = project_imports(root, language, originals)
            return cache[language]

        declared = declared_dependencies(root, manifest_originals) if NO_NEW_DEPENDENCIES in constraints else set()
        problems: list[str] = []
        for path, original, current in pairs:
            for problem in _edit_problems(list(constraints), path, original, current, root, used, declared):
                if problem not in problems:
                    problems.append(problem)
        return problems
    except Exception as exc:
        logger.debug("Turn-end constraint check failed: %s", exc)
        return []


# --------------------------------------------------------------------------- #
# Protected files (requirements.py PROTECTED items)
# --------------------------------------------------------------------------- #

def protected_paths_of(requirements: Any) -> list[str]:
    """Files of the PROTECTED requirements of a requirements.RequirementSet (public attributes only)."""
    paths: list[str] = []
    try:
        for item in getattr(requirements, "items", None) or []:
            if getattr(item, "kind", "") == "protected":
                for name in getattr(item, "files", None) or []:
                    if name and name not in paths:
                        paths.append(str(name))
    except Exception as exc:
        logger.debug("Protected paths not read: %s", exc)
    return paths


def _without_dot_slash(path: str) -> str:
    """`./a/b` -> `a/b` (only the `./` prefixes: `.env` keeps its dot, unlike lstrip("./"))."""
    path = path.replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    return path


def _matches(changed: str, mentioned: str) -> bool:
    changed, mentioned = _without_dot_slash(changed), _without_dot_slash(mentioned)
    return bool(changed and mentioned) and (changed == mentioned or changed.endswith("/" + mentioned)
                                            or mentioned.endswith("/" + changed))


def protected_edit_warning(protected_paths: list[str], path: Path | str, root: Path | str) -> str:
    """Warning for an edit of a file the user said not to touch ("" = not protected)."""
    try:
        relative = _relative(path, Path(root))
        hit = next((name for name in protected_paths or [] if _matches(relative, name)), None)
    except Exception:
        return ""
    if not hit:
        return ""
    return (f"[Constraint] The user asked not to modify {hit}, and this edit changes it. Undo this change unless "
            "the user explicitly asked for it in a later message.")
