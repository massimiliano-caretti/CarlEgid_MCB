"""
Knowledge-cutoff rule: external calls added by an edit (Python / JS imports), the installed package and its install
date, the model's knowledge cutoff (settings, else the model's metadata), and the note asking to check the real API. Part of
engine/coding/turn/project_knowledge.py (the facade re-exports every name).
"""

from __future__ import annotations

import ast
import logging
import re
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from engine.coding.knowledge.base import _json, _read, walk_sources

logger = logging.getLogger(__name__)


# --------------------------------------------------------------------------- #
# Knowledge-cutoff rule
# --------------------------------------------------------------------------- #

JS_BUILTINS = {"fs", "path", "os", "http", "https", "url", "util", "events", "stream", "crypto", "child_process", "zlib",
               "assert", "buffer", "net", "tls", "dns", "readline", "process", "querystring", "worker_threads", "timers",
               "cluster", "module", "perf_hooks", "string_decoder", "vm", "v8", "async_hooks", "test"}
JS_SUFFIXES = {".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".mts", ".cts"}


def added_text(call: dict) -> str:
    """The code an edit call adds (new_string / edits / content)."""
    arguments = call.get("arguments") or {}
    pieces = []
    if isinstance(arguments.get("new_string"), str):
        pieces.append(arguments["new_string"])
    for edit in arguments.get("edits") or []:
        if isinstance(edit, dict) and isinstance(edit.get("new_string"), str):
            pieces.append(edit["new_string"])
    if isinstance(arguments.get("content"), str):
        pieces.append(arguments["content"])
    return "\n".join(pieces)


def removed_text(call: dict) -> str:
    arguments = call.get("arguments") or {}
    pieces = [arguments["old_string"]] if isinstance(arguments.get("old_string"), str) else []
    pieces += [edit["old_string"] for edit in arguments.get("edits") or []
               if isinstance(edit, dict) and isinstance(edit.get("old_string"), str)]
    return "\n".join(pieces)


def _is_local_python(root: Path, top: str) -> bool:
    return any((base / f"{top}.py").is_file() or (base / top).is_dir() for base in (root, root / "src"))


def _python_imports(text: str) -> tuple[dict[str, str], dict[str, str]]:
    """(alias -> module, imported name -> "module.name") of absolute imports."""
    aliases: dict[str, str] = {}
    names: dict[str, str] = {}
    try:
        tree = ast.parse(text)
        nodes = list(ast.walk(tree))
    except (SyntaxError, ValueError, RecursionError):
        nodes = []
        for match in re.finditer(r"^\s*import\s+([\w.]+)(?:\s+as\s+(\w+))?", text, re.MULTILINE):
            aliases[match.group(2) or match.group(1).split(".")[0]] = match.group(1) if match.group(2) else match.group(1).split(".")[0]
        for match in re.finditer(r"^\s*from\s+([\w.]+)\s+import\s+([\w, ]+)", text, re.MULTILINE):
            for name in match.group(2).split(","):
                if name.strip():
                    names[name.strip().split(" as ")[-1].strip()] = f"{match.group(1)}.{name.strip().split(' as ')[0].strip()}"
    for node in nodes:
        if isinstance(node, ast.Import):
            for alias in node.names:
                aliases[alias.asname or alias.name.split(".")[0]] = alias.name if alias.asname else alias.name.split(".")[0]
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for alias in node.names:
                names[alias.asname or alias.name] = f"{node.module}.{alias.name}"
    return aliases, names


def _js_imports(text: str) -> tuple[dict[str, str], dict[str, str]]:
    aliases: dict[str, str] = {}
    names: dict[str, str] = {}
    for match in re.finditer(r"""import\s+(?:(\w+)\s*,?\s*)?(?:\{([^}]*)\}|\*\s+as\s+(\w+))?\s*from\s*['"]([^'"]+)['"]""", text):
        default, named, star, module = match.groups()
        if default:
            aliases[default] = module
        if star:
            aliases[star] = module
        for item in (named or "").split(","):
            item = item.strip()
            if item:
                original, _, local = item.partition(" as ")
                names[(local or original).strip()] = f"{module}.{original.strip()}"
    for match in re.finditer(r"""(?:const|let|var)\s+(\w+)\s*=\s*require\(\s*['"]([^'"]+)['"]\s*\)""", text):
        aliases[match.group(1)] = match.group(2)
    for match in re.finditer(r"""(?:const|let|var)\s+\{([^}]*)\}\s*=\s*require\(\s*['"]([^'"]+)['"]\s*\)""", text):
        for item in match.group(1).split(","):
            original, _, local = item.strip().partition(":")
            if original.strip():
                names[(local or original).strip()] = f"{match.group(2)}.{original.strip()}"
    return aliases, names


def _js_package(module: str) -> str | None:
    if module.startswith((".", "/", "node:")) or module.split("/")[0] in JS_BUILTINS:
        return None
    parts = module.split("/")
    return "/".join(parts[:2]) if module.startswith("@") and len(parts) > 1 else parts[0]


def external_calls(root: Path, relative: str, added: str, full_text: str, removed: str = "") -> dict[str, set[str]]:
    """{package: {symbols}} of calls to external packages that the added code introduces."""
    root = Path(root)
    suffix = Path(relative).suffix.lower()
    found: dict[str, set[str]] = {}
    if suffix in (".py", ".pyw"):
        aliases, names = _python_imports(full_text or added)
        add_aliases, add_names = _python_imports(added)
        aliases.update(add_aliases)
        names.update(add_names)
        stdlib = set(getattr(sys, "stdlib_module_names", ())) | {"__future__"}

        def package_of(module: str) -> str | None:
            top = module.split(".")[0]
            return None if (top in stdlib or _is_local_python(root, top)) else top
        call_pattern = r"(?<![\w.]){name}((?:\.[A-Za-z_]\w*)*)\s*\("
    elif suffix in JS_SUFFIXES:
        aliases, names = _js_imports(full_text or added)
        add_aliases, add_names = _js_imports(added)
        aliases.update(add_aliases)
        names.update(add_names)
        package_of = _js_package                                    # type: ignore[assignment]
        call_pattern = r"(?<![\w.$]){name}((?:\.[A-Za-z_$][\w$]*)*)\s*\("
    else:
        return {}
    removed_symbols: set[str] = set()

    def collect(text: str, into: dict[str, set[str]]) -> None:
        for alias, module in aliases.items():
            package = package_of(module)
            if not package:
                continue
            for match in re.finditer(call_pattern.format(name=re.escape(alias)), text):
                if match.group(1):
                    into.setdefault(package, set()).add(f"{module}{match.group(1)}")
        for name, qualified in names.items():
            module = qualified.rsplit(".", 1)[0]
            package = package_of(module)
            if package and re.search(call_pattern.format(name=re.escape(name)), text):
                into.setdefault(package, set()).add(qualified)

    collect(added, found)
    if removed:
        before: dict[str, set[str]] = {}
        collect(removed, before)
        removed_symbols = {symbol for symbols in before.values() for symbol in symbols}
    return {package: symbols - removed_symbols for package, symbols in found.items() if symbols - removed_symbols}


@dataclass
class InstalledPackage:
    name: str
    version: str = ""
    installed: date | None = None          # install date of the files (lower bound of the release date unknown offline)
    location: str = ""


def _site_packages(root: Path) -> list[Path]:
    found = []
    for env in (".venv", "venv", "env", ".env"):
        base = root / env
        if base.is_dir():
            found += sorted(base.glob("lib/python*/site-packages")) + sorted(base.glob("Lib/site-packages"))
    return found


def _normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "_", name).lower()


def installed_package(root: Path, package: str, language: str) -> InstalledPackage | None:
    root = Path(root)
    if language == "js":
        manifest = root / "node_modules" / package / "package.json"
        if manifest.is_file():
            data = _json(manifest)
            return InstalledPackage(package, str(data.get("version") or ""),
                                    date.fromtimestamp(manifest.stat().st_mtime), str(manifest.parent))
        return None
    wanted = _normalize(package)
    for site in _site_packages(root):
        for dist in site.glob("*.dist-info"):
            name = dist.name[:-len(".dist-info")].rsplit("-", 1)[0]
            top_level = _read(dist / "top_level.txt", 4000).split()
            if _normalize(name) == wanted or package in top_level:
                metadata = dist / "METADATA"
                version = re.search(r"^Version:\s*(\S+)", _read(metadata, 4000), re.MULTILINE)
                when = date.fromtimestamp(metadata.stat().st_mtime) if metadata.is_file() else None
                return InstalledPackage(name, version.group(1) if version else "", when, str(site / package))
    try:
        from engine.coding.workspace.environment import cached_facts
        facts = cached_facts(root)
    except Exception:
        facts = None
    for line in ((facts.dependencies.get("Python") or []) if facts else []):
        name, _, version = line.partition(" ")
        if _normalize(name) == wanted:
            return InstalledPackage(name, version.strip())
    return None


def model_cutoff(cutoffs: dict[str, str] | None, model_name: str) -> date | None:
    """
    Training-data cutoff of the model (the end of its month): the longest model prefix of the settings wins (the
    owner's override), then the cutoff the model's own metadata states (engine/llm/catalogue/model_cutoff.py,
    /api/show), then the settings' "default", never later than the model file's date (it cannot know what came after).
    """
    from engine.llm.catalogue.model_cutoff import metadata_of, month_end
    cutoffs = dict(cutoffs or {})
    best = ""
    for prefix in cutoffs:
        if prefix != "default" and (model_name or "").lower().startswith(prefix.lower()) and len(prefix) > len(best):
            best = prefix
    if best:
        return month_end(str(cutoffs.get(best) or ""))
    stated, _, upper = metadata_of(model_name or "")
    if stated:
        return month_end(stated)
    default, bound = month_end(str(cutoffs.get("default") or "")), month_end(upper)
    return min(default, bound) if default and bound else default


def symbol_known(root: Path, relative: str, package: str, symbol: str) -> bool:
    """Does another file of the project already call this symbol (repository index first, bounded text scan else)?"""
    attribute = symbol.rsplit(".", 1)[-1]
    try:
        from engine.coding.repo_index import existing_index
        index = existing_index(root)
    except Exception:
        index = None
    if index is not None:
        try:
            # the package itself or one of its submodules (pkg.sub, JS pkg/sub): not "pkgfoo"; LIKE wildcards escaped
            escaped = re.sub(r"([\\%_])", r"\\\1", package)
            rows = index.query(
                "SELECT 1 FROM refs r JOIN files f ON f.id = r.file_id WHERE r.callee = ? AND f.path != ? AND r.file_id IN "
                "(SELECT file_id FROM imports WHERE module = ? OR module LIKE ? ESCAPE '\\' OR module LIKE ? ESCAPE '\\') "
                "LIMIT 1",
                (attribute, relative, package, f"{escaped}.%", f"{escaped}/%"))
            return bool(rows)
        except Exception as exc:
            logger.debug("Repository index query failed, using a text scan: %s", exc)
    suffix = Path(relative).suffix.lower()
    scanned = 0
    for other in walk_sources(Path(root), 4000):
        if other.as_posix() == relative or (other.suffix.lower() in JS_SUFFIXES) != (suffix in JS_SUFFIXES):
            continue
        scanned += 1
        if scanned > 400:
            break
        text = _read(Path(root) / other, 200_000)
        if package in text and re.search(rf"(?<![\w$]){re.escape(attribute)}\s*\(", text):
            return True
    return False


# A test file calls its own runner, and the next run of the test checks the call by itself: "pytest.raises is not used
# anywhere else in the project" sent the model to look up the API of pytest (7 recorded runs)
TEST_RUNNERS = frozenset({"pytest", "jest", "@jest/globals", "vitest", "mocha", "chai"})


def cutoff_note(root: Path, relative: str, added: str, full_text: str, removed: str = "",
                cutoffs: dict[str, str] | None = None, model_name: str = "", seen: set[str] | None = None) -> str:
    """The "check the API first" note for the external calls an edit adds ("" when nothing to say)."""
    from engine.coding.workspace.request_protections import is_test_path
    calls = external_calls(root, relative, added, full_text, removed)
    if not calls:
        return ""
    seen = seen if seen is not None else set()
    cutoff = model_cutoff(cutoffs, model_name)
    language = "js" if Path(relative).suffix.lower() in JS_SUFFIXES else "python"
    lines = []
    test_file = is_test_path(relative)
    for package, symbols in sorted(calls.items()):
        if package in seen or (test_file and package in TEST_RUNNERS):
            continue
        seen.add(package)
        info = installed_package(root, package, language)
        newer = bool(info and info.installed and cutoff and info.installed > cutoff)
        unknown = sorted(symbol for symbol in symbols if not symbol_known(root, relative, package, symbol))
        if not (newer or unknown):
            continue
        reasons = []
        if newer:
            reasons.append(f"installed {info.version or 'version'} on {info.installed.isoformat()}, after your training "
                           f"data ({cutoff.isoformat() if cutoff else '?'}): its API may have changed")
        if unknown:
            reasons.append(f"{', '.join(unknown[:4])} {'is' if len(unknown) == 1 else 'are'} not used anywhere else in "
                           "the project")
        source = f"; installed source: {info.location}" if info and info.location else ""
        lines.append(f"- {package}: {'; '.join(reasons)}{source}")
    if not lines:
        return ""
    return ("[Check the API before relying on it] The code you just wrote calls external packages from memory:\n"
            + "\n".join(lines) + "\nVerify the exact names and signatures with lookup_api (or read the installed "
            "source, or the official docs with web_search) and fix the code if they differ.")
