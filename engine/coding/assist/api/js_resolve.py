"""
JavaScript / TypeScript resolution of the API cards (engine/coding/assist/api_cards.py): the package's .d.ts
declarations (package.json types / exports, @types/<pkg>, node_modules of the edited file's folders first) and the
files they reference, regex declarations, version from package.json.
"""

from __future__ import annotations

import difflib
import re
from pathlib import Path

from engine.coding.assist.api.model import MAX_DTS_BYTES, MAX_DTS_FILES, ApiInfo, ApiName, _read_json
from engine.coding.assist.api.names import project_local_names
from engine.coding.turn.project_knowledge import _js_package


DTS_SUFFIXES = (".d.ts", ".d.mts", ".d.cts")


def _types_of(entry: object) -> str:
    """The "types" of one export condition (nested conditions: import / require / default ...)."""
    if isinstance(entry, str):
        return entry if entry.endswith(DTS_SUFFIXES) else ""
    if isinstance(entry, dict):
        if isinstance(entry.get("types"), str):
            return entry["types"]
        for value in entry.values():
            found = _types_of(value)
            if found:
                return found
    return ""


def _types_field(manifest: dict, subpath: str = "") -> str:
    if not subpath:
        for key in ("types", "typings"):
            if isinstance(manifest.get(key), str):
                return manifest[key]
    exports = manifest.get("exports")
    if isinstance(exports, dict):
        keyed = any(str(key).startswith(".") for key in exports)
        entry = exports.get(f"./{subpath}" if subpath else ".") if keyed else (exports if not subpath else None)
        return _types_of(entry)
    return ""


def _dts_candidates(base: Path, subpath: str) -> list[Path]:
    manifest = _read_json(base / "package.json")
    declared = _types_field(manifest, subpath)
    candidates = [base / declared] if declared and not _escapes(declared.removeprefix("./")) else []
    if subpath:
        candidates += [base / f"{subpath}{suffix}" for suffix in DTS_SUFFIXES]
        candidates += [base / subpath / f"index{suffix}" for suffix in DTS_SUFFIXES]
    else:
        candidates += [base / f"index{suffix}" for suffix in DTS_SUFFIXES]
    return candidates


def _escapes(specifier: str) -> bool:
    """A package name / subpath that would leave its folder ("..", an absolute path)."""
    text = str(specifier or "").replace("\\", "/")
    return text.startswith("/") or ".." in text.split("/")


def _types_package(package: str) -> str:
    return "@types/" + (package[1:].replace("/", "__") if package.startswith("@") else package)


def package_dir(root: Path, package: str, start: Path | None = None) -> Path | None:
    """node_modules/<package> in the folder of `start` or one of its parents up to the root (monorepos), else root."""
    if _escapes(package):
        return None                                   # "lodash/../../..": never a folder outside node_modules
    root = Path(root)
    folders: list[Path] = []
    if start is not None:
        folder = Path(start) if Path(start).is_dir() else Path(start).parent
        while True:
            folders.append(folder)
            if folder == root or folder == folder.parent or not folder.is_relative_to(root):
                break
            folder = folder.parent
    if root not in folders:
        folders.append(root)
    for base in folders:
        candidate = base / "node_modules" / package
        if candidate.is_dir():
            return candidate
    return None


def package_version(folder: Path | None) -> str:
    return str(_read_json(folder / "package.json").get("version") or "") if folder else ""


def dts_entries(root: Path, module: str, package: str, start: Path | None = None) -> list[Path]:
    """Declaration entry files for an import specifier (the package's own types first, then @types)."""
    subpath = module[len(package):].lstrip("/")
    if _escapes(subpath):
        return []
    entries: list[Path] = []
    for name in (package, _types_package(package)):
        base = package_dir(root, name, start)
        if base is not None:
            entries += [p for p in _dts_candidates(base, subpath) if p.is_file() and p not in entries]
    return entries


DTS_REFERENCES = re.compile(r"""(?:from\s+|import\s*\(\s*|reference\s+path\s*=\s*)['"](\.{1,2}/[^'"]+)['"]""")
# re-exports / references of ANOTHER package: `export * from "pkg"`, `export { a } from "@s/pkg/sub"`,
# `/// <reference types="pkg" />`
DTS_PACKAGE_REFERENCES = re.compile(
    r"""(?:export\s+(?:type\s+)?(?:\*(?:\s+as\s+[\w$]+)?|\{[^}]*\})\s+from\s+|reference\s+types\s*=\s*)"""
    r"""['"]([^'"./][^'"]*)['"]""")


def _referenced(path: Path, text: str) -> list[Path]:
    found = []
    for target in DTS_REFERENCES.findall(text):
        base = (path.parent / target).resolve()
        stem = re.sub(r"\.(?:d\.ts|d\.mts|d\.cts|ts|mts|cts|js|mjs|cjs)$", "", str(base))
        preferred = {".mjs": ".d.mts", ".mts": ".d.mts", ".cjs": ".d.cts", ".cts": ".d.cts"}.get(base.suffix, ".d.ts")
        suffixes = [preferred, *[s for s in DTS_SUFFIXES if s != preferred]]
        candidates = [Path(stem + suffix) for suffix in suffixes] + [Path(stem) / f"index{s}" for s in DTS_SUFFIXES]
        for candidate in [*candidates, base]:
            if candidate.is_file() and candidate.name.endswith((".ts", ".mts", ".cts")):
                found.append(candidate)
                break
    return found


def read_declarations(entries: list[Path], root: Path | None = None) -> tuple[list[tuple[Path, str]], bool]:
    """
    (path, text) of the entries and the files they reference, breadth first: relative imports and re-exports of
    other installed packages (`export * from "pkg"`). True when the walk is incomplete: the caps cut it, or a
    re-exported package could not be followed (a missing member is then "unknown", never "not found").
    """
    queue, seen, files, total, incomplete = list(entries), set(), [], 0, False
    while queue:
        path = queue.pop(0)
        if path in seen:
            continue
        if len(files) >= MAX_DTS_FILES or total >= MAX_DTS_BYTES:
            return files, True
        seen.add(path)
        try:
            text = path.read_text(encoding="utf-8", errors="replace")[:MAX_DTS_BYTES - total]
        except OSError:
            continue
        total += len(text)
        files.append((path, text))
        queue += [p for p in _referenced(path, text) if p not in seen]
        for specifier in DTS_PACKAGE_REFERENCES.findall(text):
            package = _js_package(specifier)
            followed = dts_entries(root, specifier, package, path.parent) if root is not None and package else []
            if not followed:
                incomplete = True
            queue += [p for p in followed if p not in seen]
    return files, incomplete


def _balanced_signature(text: str, start: int) -> str:
    """Declaration from start through the balanced parameter list and its return type (one line, capped)."""
    depth, index, opened = 0, start, False
    limit = min(len(text), start + 1500)
    while index < limit:
        char = text[index]
        if char in "(<{[":
            depth += 1
            opened = opened or char == "("
        elif char in ")}]" or (char == ">" and text[index - 1] != "="):      # "=>" is not a closing bracket
            depth -= 1
        elif depth == 0 and opened and char in ";\n{":
            break
        index += 1
    return re.sub(r"\s+", " ", text[start:index]).strip().rstrip("{").strip()


def _class_members(text: str, start: int) -> list[str]:
    brace = text.find("{", start)
    if brace < 0:
        return []
    depth, index = 0, brace
    limit = min(len(text), brace + 20_000)
    while index < limit:
        depth += {"{": 1, "}": -1}.get(text[index], 0)
        if depth == 0:
            break
        index += 1
    body = text[brace + 1:index]
    members: list[str] = []
    pattern = r"^\s{1,8}(?:(?:public|static|readonly|async|abstract|protected|get|set)\s+)*([A-Za-z_$][\w$]*)\??\s*[(<:]"
    for match in re.finditer(pattern, body, re.MULTILINE):
        name = match.group(1)
        if name not in members and name not in ("private", "constructor"):
            members.append(name)
    return members[:30]


def _dts_patterns(name: str) -> list[tuple[str, re.Pattern]]:
    n = re.escape(name)
    lead = r"^[ \t]*(?:export\s+)?(?:declare\s+)?(?:default\s+)?"
    return [
        ("function", re.compile(lead + rf"(?:async\s+)?function\s+{n}\b\s*(?:<[^\n]*?>)?\s*\(", re.MULTILINE)),
        ("class", re.compile(lead + rf"(?:abstract\s+)?(class|interface)\s+{n}\b", re.MULTILINE)),
        ("const", re.compile(lead + rf"(?:const|let|var)\s+{n}\s*:", re.MULTILINE)),
        ("method", re.compile(rf"^[ \t]+(?:(?:static|readonly|public|async)\s+)*{n}\s*\??\s*(?:<[^\n]*?>)?\s*\(",
                              re.MULTILINE)),
        ("type", re.compile(lead + rf"(?:type|enum|namespace)\s+{n}\b", re.MULTILINE)),
    ]


def _declared_names(files: list[tuple[Path, str]]) -> list[str]:
    names: set[str] = set()
    for _path, text in files:
        names.update(re.findall(r"(?:function|class|interface|const|let|var|type|enum|namespace)\s+([A-Za-z_$][\w$]*)",
                                text))
        names.update(re.findall(r"^[ \t]+([A-Za-z_$][\w$]*)\s*\??\s*(?:<[^(\n]*?>)?\s*\(", text, re.MULTILINE))
    return sorted(names)


def find_declaration(files: list[tuple[Path, str]], member: str) -> tuple[str, str, list[str], int] | None:
    """(kind, signature, members, overloads) of the first declaration of member in the files, or None."""
    for kind, pattern in _dts_patterns(member):
        for _path, text in files:
            matches = list(pattern.finditer(text))
            if not matches:
                continue
            first = matches[0]
            if kind == "class":
                return first.group(1), f"{first.group(1)} {member}", _class_members(text, first.end()), 0
            start = first.start() + len(first.group(0)) - len(first.group(0).lstrip())
            return kind, _balanced_signature(text, start), [], len(matches) - 1
    return None


def resolve_js(root: Path, names: list[ApiName], start: Path | None = None) -> dict[str, ApiInfo]:
    """
    {name: ApiInfo} from the installed packages' type declarations (no process is started). `start`: the edited
    file, whose folder's node_modules (and its parents' up to the root) are searched first.
    """
    results: dict[str, ApiInfo] = {}
    has_modules = (root / "node_modules").is_dir()
    local = project_local_names(root)[1]
    for item in names:
        module = item.module or item.package
        member = item.name.rsplit(".", 1)[-1]
        folder = package_dir(root, item.package, start)
        info = ApiInfo(item.name, "js", "unknown", package=item.package, version=package_version(folder))
        results[item.name] = info
        if folder is None:
            # a workspace package of a monorepo is not "missing": only a package nobody defines is
            info.status = "not-installed" if has_modules and item.package not in local else "unknown"
            continue
        entries = dts_entries(root, module, item.package, start)
        if not entries:
            info.status = "no-types"
            continue
        files, truncated = read_declarations(entries, root)
        found = find_declaration(files, member)
        if found:
            info.kind, info.signature, info.members, overloads = found
            info.status = "ok"
            if overloads:
                info.doc = f"+{overloads} overloads"
        elif not truncated:
            info.status = "missing"
            info.parent, info.missing = module, member
            info.similar = difflib.get_close_matches(member, _declared_names(files), n=4, cutoff=0.6)
    return results


def _js_declared(root: Path) -> list[str]:
    manifest = _read_json(root / "package.json")
    names: list[str] = []
    for key in ("dependencies", "devDependencies"):
        section = manifest.get(key)
        if isinstance(section, dict):
            names += [str(name) for name in section if str(name) not in names]
    return names
