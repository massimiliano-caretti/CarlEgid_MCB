"""
API cards: the REAL signatures of the external names an edit starts using, injected next to the edit.

A small model misremembers APIs (parameter names, methods that do not exist, the API of another library or of an
older version). Instead of hoping it calls lookup_api, the card is computed right after an edit of a code file and
appended as a step note: the model sees the installed signature of every new external call before its next step.

  1. Names newly used by the edit (in the text after the edit but not before it, or on changed lines):
       Python   ast: imports (`import x`, `from x import y`), attribute chains through an imported alias
                (`np.linalg.solve`), constructor chains best effort (`pd.DataFrame(...).merge` -> DataFrame.merge);
                regex fallback when the file does not parse (edits are often half-written)
       JS / TS  import / require bindings (project_knowledge._js_imports) + `alias.member(` / `name(` calls
       Go       import paths + `alias.Exported` uses
     Project-local modules (a file / folder under the root, `src/` or next to the edited file, and the packages
     of a monorepo anywhere in the tree: project_local_names) are skipped; the Python standard library is kept
     (small models misremember it too) but ranked after third-party names.
  2. Resolution, deterministic and bounded:
       Python   ONE batched subprocess with the project's interpreter (RESOLVE_SCRIPT): it imports the modules, so
                it runs in the chat's sandbox (network off, project read-only); without an isolated sandbox only
                the standard library and packages installed outside the project are imported (run_json_script).
                One JSON line per name, flushed, so a hang keeps the partial results; killed after timeout_s.
                "DOES NOT EXIST" only when provable: a module that fails to import here, an attribute that may be
                set dynamically (setattr, __getattr__, fields, a name the class source mentions) is "unknown"
       JS / TS  the package's declarations (package.json "types"/"typings"/"exports" conditions, index.d.ts /
                .d.mts / .d.cts, @types/<pkg>; node_modules of the edited file's folders first: monorepos) and the
                files they reference, re-exported packages included (capped); a member not found while something
                was not followed is "unknown"; regex declarations, version from package.json
       Go       `go doc pkg.Name` (only when `go` is on PATH; GOPROXY=off: never the network)
  3. Rendering within a char budget, highest value first:
       names that DO NOT EXIST (the hallucinated API, with the similar real members) -> third-party -> stdlib.

    card = api_card(root, path, before, after, cache, context=ctx)   # "" when there is nothing useful to say
    header = version_header(root, python)                 # "Installed versions: pandas 2.2.1, numpy 1.26.4, ..."

ApiCache (one per chat or per turn) keeps the resolved results keyed by (interpreter, name) and the names already
shown in the current turn, so each name is shown once. Nothing here calls a model or raises into the caller.

Layout (this module is the public facade: everything of engine/coding/assist/api/ is re-exported, `from api_cards
import X` keeps working):

  api/resolver_script.py   GUARD_PRELUDE, RESOLVE_SCRIPT, VERSIONS_SCRIPT (run by the project's interpreter)
  api/model.py             limits, ApiName, ApiInfo, ApiCache
  api/runner.py            subprocess helpers of run_json_script (restricted run, JSON records, kill on timeout)
  api/names.py             names an edit starts using (new_names, python_names, js_names, go_names, project_local_names)
  api/python_resolve.py    ApiInfo of a resolver record, installed versions read from a venv without running it
  api/js_resolve.py        .d.ts resolution (resolve_js, package_dir, package_version, read_declarations)
  api/go_resolve.py        `go doc` resolution (resolve_go)
  api/render.py            render_card, render_line, check_keywords, short_signature
  api_cards.py             sandbox_isolated, run_json_script, resolve_python, api_card, version_header: tests patch
                           api_cards.sandbox_isolated / api_cards.run_json_script, so the functions that read them
                           live here
"""

from __future__ import annotations

import ast  # noqa: F401  (re-exported: the module namespace stays the same)
import difflib  # noqa: F401
import json  # noqa: F401
import logging
import os
import re  # noqa: F401
import shutil  # noqa: F401  (tests patch api_cards.shutil.which)
import signal  # noqa: F401
import subprocess  # noqa: F401
import sys
import textwrap  # noqa: F401
import time
from dataclasses import dataclass, field, replace  # noqa: F401
from pathlib import Path
from typing import TYPE_CHECKING

from engine.coding.assist.api.go_resolve import _go_versions, _parse_go_doc, resolve_go  # noqa: F401
from engine.coding.assist.api.js_resolve import (DTS_PACKAGE_REFERENCES, DTS_REFERENCES, DTS_SUFFIXES,  # noqa: F401
                                                 _balanced_signature, _class_members, _declared_names,
                                                 _dts_candidates, _dts_patterns, _js_declared, _referenced,
                                                 _types_field, _types_of, _types_package, dts_entries,
                                                 find_declaration, package_dir, package_version, read_declarations,
                                                 resolve_js)
from engine.coding.assist.api.model import (DEFAULT_BUDGET_CHARS, DEFAULT_TIMEOUT_S, GO_SUFFIXES,  # noqa: F401
                                            HEADER, MAX_DOC_CHARS, MAX_DTS_BYTES, MAX_DTS_FILES, MAX_GO_NAMES,
                                            MAX_LINE_CHARS, MAX_LISTED_MEMBERS, MAX_NAMES, MAX_SIGNATURE_CHARS,
                                            MAX_VERSION_ITEMS, PY_SUFFIXES, ApiCache, ApiInfo, ApiName, _read_json)
from engine.coding.assist.api.names import (GO_IMPORT_BLOCK, GO_IMPORT_LINE, LOCAL_SCAN_DEPTH,  # noqa: F401
                                            LOCAL_SCAN_DIRS, LOCAL_SCAN_TTL_S, LOCAL_SKIPPED_DIRS,
                                            PYTHON_PACKAGE_MARKERS, _add, _chain, _go_default_alias,
                                            _go_module_path, _line_of, _local_cache, _python_keywords,
                                            _python_local, _python_stdlib, _python_uses_ast, _python_uses_regex,
                                            changed_lines, go_names, js_names, language_of, new_names,
                                            project_local_names, python_names)
from engine.coding.assist.api.python_resolve import (_normalized, _python_declared, _python_info,  # noqa: F401
                                                     _static_versions)
from engine.coding.assist.api.render import (_bad_keywords_line, _clip, _found_line, _library,  # noqa: F401
                                             _members_text, _missing_line, _rank, check_keywords, render_card,
                                             render_line, short_signature)
from engine.coding.assist.api.resolver_script import (GUARD_PRELUDE, GUARD_VARIABLE, RESOLVE_SCRIPT,  # noqa: F401
                                                      VERSIONS_SCRIPT)
from engine.coding.assist.api.runner import (_inside, _interpreter_dirs, _kill, _project_interpreter,  # noqa: F401
                                             _restricted_env, _restricted_run, _run_records)
from engine.coding.turn.project_knowledge import (JS_SUFFIXES, _is_local_python, _js_imports, _js_package,  # noqa: F401
                                             _python_imports)
from engine.coding.strategies.test_runner import project_python
from engine.core.service_views import SettingsView
from engine.core import foreign_dirs

if TYPE_CHECKING:
    from engine.tools.framework.base import ToolContext

logger = logging.getLogger(__name__)


# --------------------------------------------------------------------------- #
# Subprocess helper (shared with usage_examples)
# --------------------------------------------------------------------------- #

def sandbox_isolated(context: "ToolContext | None") -> bool:
    """True when the chat's sandbox really isolates the code it runs (profile not off, bubblewrap usable)."""
    if context is None:
        return False
    try:
        from engine.sandbox import core as sandbox
        services: SettingsView = context.services
        profile = sandbox.normalize_profile(getattr(services.settings.agent, "sandbox", sandbox.PROFILE_TASK))
        return profile != sandbox.PROFILE_OFF and sandbox.isolation_available(services.settings.agent)
    except Exception as exc:
        logger.debug("sandbox state not read: %s", exc)
        return False


def run_json_script(python: str, script: str, payload: object, cwd: Path, timeout_s: float, *,
                    context: "ToolContext | None" = None, trusted: bool = False, label: str = "api script") -> list[dict]:
    """
    Runs `python -c script` with payload as JSON on stdin; the JSON objects printed one per line (partial on timeout).

    The script imports modules, which runs their code, so where it runs depends on the isolation available:
      - context with an isolated sandbox: inside the chat's sandbox (purpose "tests", network off, the project
        `cwd` read-only, nothing of the project writable), the project's modules importable
      - otherwise (no bubblewrap, sandbox off, no context): isolated mode `python -I` from a neutral folder with an
        import guard (GUARD_PRELUDE): only the standard library and distributions installed OUTSIDE the project are
        imported (anything else reports "not imported"); an interpreter living inside the project is not started
      - trusted=True: a plain subprocess in `cwd` (tests, callers that isolate the run themselves)
    """
    cwd = Path(cwd)
    command, env, start = [python, "-c", script], None, cwd
    if trusted:
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1", "MPLBACKEND": "Agg"}
    elif sandbox_isolated(context):
        from engine.sandbox import core as sandbox
        try:
            plan = sandbox.plan_for(context, purpose=sandbox.PURPOSE_TESTS, readable=[cwd, *_interpreter_dirs(python)],
                                    cwd=cwd, network=False, timeout_s=timeout_s, include_project=False)
        except Exception as exc:
            logger.debug("%s: sandbox plan failed: %s", label, exc)
            return []
        if not plan.isolated:
            return _restricted_run(python, script, payload, cwd, timeout_s, label)
        command = plan.wrap(command)
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONDONTWRITEBYTECODE": "1", "MPLBACKEND": "Agg"}
        records = _run_records(command, payload, start, env, timeout_s, label)
        sandbox.record_run(context.workspace, {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "label": label[:200], **plan.describe(),
                                  "records": len(records)})
        return records
    else:
        return _restricted_run(python, script, payload, cwd, timeout_s, label)
    return _run_records(command, payload, start, env, timeout_s, label)


# --------------------------------------------------------------------------- #
# Resolution: Python
# --------------------------------------------------------------------------- #

def resolve_python_with_version(names: list[ApiName], python: str, root: Path,
                                timeout_s: float = DEFAULT_TIMEOUT_S, *, context: "ToolContext | None" = None,
                                trusted: bool = False) -> tuple[dict[str, ApiInfo], str]:
    """
    ({name: ApiInfo}, interpreter version) from ONE subprocess of the project's interpreter (partial on timeout),
    run in the chat's sandbox or restricted (run_json_script).
    """
    if not names:
        return {}, ""
    payload = [{"name": item.name, "soft": item.soft} for item in names]
    results: dict[str, ApiInfo] = {}
    version = ""
    for record in run_json_script(python, RESOLVE_SCRIPT, payload, root, timeout_s, context=context, trusted=trusted,
                                  label="api card"):
        if "python" in record:
            version = str(record["python"])
        elif "name" in record:
            results[str(record["name"])] = _python_info(record)
    return results, version


def resolve_python(names: list[ApiName], python: str, root: Path, timeout_s: float = DEFAULT_TIMEOUT_S, *,
                   context: "ToolContext | None" = None, trusted: bool = False) -> dict[str, ApiInfo]:
    """{name: ApiInfo} resolved by the project's interpreter."""
    return resolve_python_with_version(names, python, root, timeout_s, context=context, trusted=trusted)[0]


# --------------------------------------------------------------------------- #
# Public entry points
# --------------------------------------------------------------------------- #

def _cache_key(item: ApiName, python: str, root: Path) -> tuple[str, str]:
    return (python if item.language == "python" else f"{item.language}:{root}", item.name)


def api_card(root: Path | str, path: Path | str, before: str | None, after: str, cache: ApiCache | None = None,
             python: str | None = None, budget_chars: int = DEFAULT_BUDGET_CHARS,
             timeout_s: float = DEFAULT_TIMEOUT_S, *, context: "ToolContext | None" = None,
             trusted: bool = False) -> str:
    """
    The API card of an edit ("" when nothing new / nothing useful). `path` absolute or relative to root; `python`
    defaults to the project's interpreter (project_python(root, sys.executable)). `context`: the chat's tool context,
    whose sandbox runs the Python resolution (without it, or without isolation, only the standard library and
    packages installed outside the project are imported; see run_json_script). Never raises.
    """
    try:
        return _api_card(Path(root), Path(path), before, after, cache or ApiCache(), python, budget_chars, timeout_s,
                         context, trusted)
    except Exception as exc:
        logger.warning("api card failed for %s: %s", path, exc)
        return ""


def _resolve_pending(root: Path, python: str, names: list[ApiName], cache: ApiCache, timeout_s: float,
                     context: "ToolContext | None" = None, trusted: bool = False, path: Path | None = None) -> None:
    """Resolves the names not in the cache yet (one batch per language) and stores the results."""
    pending = [item for item in names if _cache_key(item, python, root) not in cache.results]
    by_language: dict[str, list[ApiName]] = {}
    for item in pending:
        by_language.setdefault(item.language, []).append(item)
    resolved: dict[str, ApiInfo] = {}
    if by_language.get("python"):
        found, version = resolve_python_with_version(by_language["python"], python, root, timeout_s,
                                                     context=context, trusted=trusted)
        resolved.update(found)
        if version:
            cache.versions[("python", python)] = version
    if by_language.get("js"):
        resolved.update(resolve_js(root, by_language["js"], path))
    if by_language.get("go"):
        resolved.update(resolve_go(root, by_language["go"], timeout_s))
    for item in pending:
        if item.name in resolved:
            cache.results[_cache_key(item, python, root)] = resolved[item.name]


def _api_card(root: Path, path: Path, before: str | None, after: str, cache: ApiCache, python: str | None,
              budget_chars: int, timeout_s: float, context: "ToolContext | None" = None, trusted: bool = False) -> str:
    path = path if path.is_absolute() else root / path
    python = python or project_python(root, sys.executable)
    # names already shown this turn come back only to report wrong keyword arguments
    names = [item for item in new_names(root, path, before, after)
             if _cache_key(item, python, root) not in cache.shown or item.keywords]
    if not names:
        return ""
    _resolve_pending(root, python, names, cache, timeout_s, context, trusted, path)
    entries: list[tuple[tuple[str, str], ApiInfo]] = []
    for item in names:
        key = _cache_key(item, python, root)
        if key in cache.results:
            info = check_keywords(cache.results[key], item.keywords)
            if info.bad_keywords or key not in cache.shown:
                entries.append((key, info))
    python_version = cache.versions.get(("python", python), "")
    card = render_card([info for _key, info in entries], budget_chars, python_version)
    shown_lines = set(card.splitlines())
    cache.shown.update(key for key, info in entries if render_line(info, python_version) in shown_lines)
    return card


def version_header(root: Path | str, python: str | None = None, cache: ApiCache | None = None,
                   max_items: int = MAX_VERSION_ITEMS, timeout_s: float = 5.0) -> str:
    """
    One line with the installed versions of the project's main declared dependencies (requirements*.txt /
    pyproject / package.json intersected with what is installed), or "" when none is known. Never raises.
    """
    try:
        root = Path(root)
        python = python or project_python(root, sys.executable)
        key = (str(root), python)
        if cache is not None and key in cache.versions:
            return cache.versions[key]
        line = _version_line(root, python, max_items, timeout_s)
        if cache is not None:
            cache.versions[key] = line
        return line
    except Exception as exc:
        logger.warning("version header failed for %s: %s", root, exc)
        return ""


MAX_SCANNED_FILES = 300


def project_python_imports(root: Path) -> list[str]:
    """Third-party top-level modules the project's Python files import (stdlib and the project's own excluded)."""
    import ast as _ast
    from engine.coding.workspace.paths import IGNORED_DIRS

    found: dict[str, None] = {}
    scanned = 0
    for folder, dirs, files in foreign_dirs.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in IGNORED_DIRS and not d.startswith("."))
        for name in sorted(files):
            if not name.endswith(".py"):
                continue
            scanned += 1
            if scanned > MAX_SCANNED_FILES:
                return list(found)
            try:
                tree = _ast.parse(Path(folder, name).read_text(encoding="utf-8"))
            except (OSError, SyntaxError, ValueError, UnicodeDecodeError):
                continue
            for node in _ast.walk(tree):
                if isinstance(node, _ast.Import):
                    tops = [alias.name.split(".")[0] for alias in node.names]
                elif isinstance(node, _ast.ImportFrom) and not node.level and node.module:
                    tops = [node.module.split(".")[0]]
                else:
                    continue
                for top in tops:
                    if top not in sys.stdlib_module_names and not _is_local_python(root, top):
                        found.setdefault(top, None)
    return list(found)


def _imported_versions(root: Path, python: str) -> list[str]:
    """
    A project that declares no dependency (a new one, live 2026-11-06 FACE_TAG: the model planned deepface and
    RetinaFace, neither installed, and pip from the shell failed): what its imports find installed, and what is
    missing, so the plan starts from the environment that really runs it.
    """
    from engine.coding.assist.api.python_resolve import static_import_versions

    imports = project_python_imports(root)[:40]
    if not imports:
        return []
    versions = static_import_versions(python, imports)
    items = []
    for name in imports:
        if name in versions:
            distribution, version = versions[name]
            label = f"{distribution} {version}".strip()
            items.append(label if _normalized_name(distribution) == _normalized_name(name) else f"{label} (import {name})")
    missing = [name for name in imports if name not in versions]
    if missing:
        items.append("NOT INSTALLED: " + ", ".join(missing))
    return items


def _normalized_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _version_line(root: Path, python: str, max_items: int, timeout_s: float) -> str:
    items: list[str] = []
    declared = _python_declared(root)[:40]
    if declared:
        if _project_interpreter(python, root):
            versions = _static_versions(python, declared)      # never start an interpreter of the project itself
        else:
            records = run_json_script(python, VERSIONS_SCRIPT, declared, root, timeout_s, label="version header")
            versions = records[-1] if records else {}
        items += [f"{name} {versions[name]}" for name in declared if versions.get(name)]
    if not declared:
        items += _imported_versions(root, python)
    for name in _js_declared(root)[:40]:
        version = package_version(package_dir(root, name))
        if version:
            items.append(f"{name} {version}")
    return "Installed versions: " + ", ".join(items[:max_items]) if items else ""
