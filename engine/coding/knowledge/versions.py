"""
The version of a dependency a coding turn relies on, read offline, and the fingerprint of the environment.

resolve_version(root, package, language) answers "which version of this library will the code really run with",
without a subprocess and without the network (TODO I220 P1 f, docs/research/2026-10-29-coding-agent-audit.md 3):

  Python   the dist-info folders of the project's virtual environment (.venv / venv / env) and of the configured
           interpreter's prefix, matched by distribution name, top_level.txt or (once per site folder) RECORD, so an
           import name that is not the distribution name (yaml -> PyYAML, sklearn -> scikit-learn) resolves;
           then uv.lock / poetry.lock / Pipfile.lock / `name==version` requirement pins; then the manifest constraint
  JS / TS  node_modules/<package>/package.json (from the edited file's folder up to the root: monorepos), then
           package-lock.json / pnpm-lock.yaml / yarn.lock / bun.lock, then the package.json range
  Rust     Cargo.lock (names compared with - and _ alike), then the Cargo.toml requirement
  Go       go.mod require lines (the longest module path that prefixes the import path), go.sum noted

The installed version and the locked one are both kept: a mismatch is a fact worth telling the model. A version
found only in a lockfile or a manifest is not "installed": the installed API cannot be read and no check can run it.

environment_fingerprint(root, python) changes when a manifest, a lockfile, the interpreter or the installed
packages change (site-packages and node_modules folder times, .package-lock.json): the key that invalidates the
cached evidence (evidence_ledger.FactCache).

versioned_doc_url() names the registry page of THAT version (PyPI, npm, docs.rs, pkg.go.dev): a locator for the model
to read when the local material does not settle a question; nothing here fetches it.
"""

from __future__ import annotations

import hashlib
import os
import platform
import re
import shutil
import threading
from dataclasses import dataclass, field
from pathlib import Path

from engine.coding.knowledge.base import _json, _read, _toml
from engine.coding.knowledge.cutoff import JS_SUFFIXES, _site_packages

PYTHON_SUFFIXES = {".py", ".pyw", ".pyi"}
# Import names whose distribution name differs and that ship no top_level.txt in common wheels
IMPORT_ALIASES = {"yaml": "pyyaml", "sklearn": "scikit-learn", "PIL": "pillow", "cv2": "opencv-python",
                  "bs4": "beautifulsoup4", "dateutil": "python-dateutil", "dotenv": "python-dotenv",
                  "jwt": "pyjwt", "google.protobuf": "protobuf", "attr": "attrs", "magic": "python-magic"}
ENV_FILES = ("pyproject.toml", "requirements.txt", "requirements-dev.txt", "setup.py", "setup.cfg", "Pipfile",
             "Pipfile.lock", "uv.lock", "poetry.lock", "package.json", "package-lock.json", "pnpm-lock.yaml",
             "yarn.lock", "bun.lock", "bun.lockb", "Cargo.toml", "Cargo.lock", "go.mod", "go.sum", "go.work",
             ".python-version", ".nvmrc", ".tool-versions", "node_modules/.package-lock.json", "node_modules")
MAX_RECORD_BYTES = 400_000


@dataclass
class ResolvedVersion:
    package: str                     # as the code names it (import name, npm package, crate, Go module)
    language: str                    # python | js | rust | go
    version: str = ""                # the version the code will run with ("" = unknown)
    source: str = "unknown"          # installed | lockfile | manifest | unknown
    locator: str = ""                # dist-info folder / package.json / lockfile path the version was read from
    distribution: str = ""           # Python distribution name, when it differs from the import name
    location: str = ""               # installed source folder (Python package / node_modules/<pkg>)
    locked: str = ""                 # version pinned by the lockfile ("" = none)
    lockfile: str = ""
    constraint: str = ""             # manifest requirement ("pandas>=2", "^4.17.0")
    notes: list[str] = field(default_factory=list)

    @property
    def installed(self) -> bool:
        return self.source == "installed"

    def label(self) -> str:
        """`pandas 2.2.1 (installed; uv.lock pins 2.2.1)` for the model's note."""
        version = self.version or "version unknown"
        where = {"installed": "installed", "lockfile": f"from {self.lockfile or 'the lockfile'}, NOT installed here",
                 "manifest": f"only the manifest constraint {self.constraint}, NOT installed here",
                 "unknown": "not found in this environment"}.get(self.source, self.source)
        extra = f"; {self.lockfile} pins {self.locked}" if self.installed and self.locked else ""
        return f"{self.package} {version} ({where}{extra})"


# --------------------------------------------------------------------------- #
# Python
# --------------------------------------------------------------------------- #

def _normalized(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


_site_index: dict[tuple[str, bool], tuple[int, dict[str, tuple[str, str, str]]]] = {}
_index_lock = threading.Lock()


def _site_map(site: Path, imports: bool = False) -> dict[str, tuple[str, str, str]]:
    """{normalized distribution name: (distribution, version, dist-info path)} of a site folder from the folder names
    alone; imports=True: {"import:" + top-level import name: ...} from top_level.txt or RECORD (read only when the
    name lookup missed: a large environment costs ~0.2 s CPU to read). Both rebuilt when the folder changes (an
    install or an uninstall adds or removes a dist-info entry)."""
    try:
        stamp = site.stat().st_mtime_ns
    except OSError:
        return {}
    with _index_lock:
        cached = _site_index.get((str(site), imports))
        if cached and cached[0] == stamp:
            return cached[1]
    found: dict[str, tuple[str, str, str]] = {}
    try:
        entries = [entry for entry in os.scandir(site) if entry.name.endswith(".dist-info")]
    except OSError:
        entries = []
    for entry in entries:
        distribution, _, version = entry.name[:-len(".dist-info")].partition("-")
        if not version:
            metadata = re.search(r"^Version:\s*(\S+)", _read(Path(entry.path) / "METADATA", 4000), re.MULTILINE)
            version = metadata.group(1) if metadata else ""
        value = (distribution, version, entry.path)
        if not imports:
            found.setdefault(_normalized(distribution), value)
            continue
        tops = _read(Path(entry.path) / "top_level.txt", 4000).split()
        if not tops:                                     # no top_level.txt (many modern wheels): the RECORD's folders
            record = _read(Path(entry.path) / "RECORD", MAX_RECORD_BYTES)
            tops = sorted({line.split("/", 1)[0] for line in record.splitlines()
                           if "/" in line and not line.split("/", 1)[0].endswith((".dist-info", ".data"))
                           and not line.startswith("..")})
        for top in tops:
            found.setdefault("import:" + top, value)
    with _index_lock:
        _site_index[(str(site), imports)] = (stamp, found)
    return found


def python_sites(root: Path, python: str = "") -> list[Path]:
    """site-packages folders the project's code runs with: its own virtual environment first, then the interpreter's."""
    sites = list(_site_packages(Path(root)))
    if python and not os.path.isabs(python):
        python = shutil.which(python) or ""
    if python:
        base = Path(os.path.abspath(python)).parent.parent
        for site in [*sorted(base.glob("lib/python*/site-packages")), base / "Lib" / "site-packages"]:
            if site.is_dir() and site not in sites:
                sites.append(site)
    return sites


def _python_locked(root: Path, distribution: str) -> tuple[str, str]:
    wanted = _normalized(distribution)
    for lock in ("uv.lock", "poetry.lock"):
        for package in _toml(root / lock).get("package") or [] if (root / lock).is_file() else []:
            if isinstance(package, dict) and _normalized(str(package.get("name") or "")) == wanted:
                return str(package.get("version") or ""), lock
    if (root / "Pipfile.lock").is_file():
        data = _json(root / "Pipfile.lock")
        for section in ("default", "develop"):
            for name, entry in (data.get(section) or {}).items():
                if _normalized(name) == wanted and isinstance(entry, dict):
                    return str(entry.get("version") or "").lstrip("="), "Pipfile.lock"
    for requirements in sorted(root.glob("requirements*.txt"))[:4]:
        for line in _read(requirements).splitlines():
            match = re.match(r"^\s*([A-Za-z0-9][\w.-]*)(?:\[[^\]]*\])?\s*==\s*([\w.+!-]+)", line)
            if match and _normalized(match.group(1)) == wanted:
                return match.group(2), requirements.name
    return "", ""


def _python_constraint(root: Path, distribution: str) -> str:
    wanted = _normalized(distribution)
    entries = [str(e) for e in ((_toml(root / "pyproject.toml").get("project") or {}).get("dependencies") or [])] \
        if (root / "pyproject.toml").is_file() else []
    for requirements in sorted(root.glob("requirements*.txt"))[:4]:
        entries += [line.split("#")[0].strip() for line in _read(requirements).splitlines()]
    for entry in entries:
        match = re.match(r"^\s*([A-Za-z0-9][\w.-]*)", entry)
        if match and _normalized(match.group(1)) == wanted:
            return entry.strip()
    return ""


def _resolve_python(root: Path, package: str, python: str) -> ResolvedVersion:
    resolved = ResolvedVersion(package, "python")
    top = package.split(".")[0]
    name = _normalized(IMPORT_ALIASES.get(package, IMPORT_ALIASES.get(top, top)))
    sites = python_sites(root, python)
    hits = [(site, _site_map(site).get(name)) for site in sites]
    if not any(hit for _, hit in hits):                  # import name != distribution name: the import index
        hits = [(site, _site_map(site, imports=True).get("import:" + top)) for site in sites]
    for site, hit in hits:
        if hit:
            distribution, version, dist_info = hit
            resolved.version, resolved.source, resolved.locator = version, "installed", dist_info
            resolved.distribution = distribution
            for name in (top, f"{top}.py"):
                if (site / name).exists():
                    resolved.location = str(site / name)
                    break
            break
    distribution = resolved.distribution or IMPORT_ALIASES.get(top, top)
    resolved.locked, resolved.lockfile = _python_locked(root, distribution)
    if not resolved.installed and resolved.locked:
        resolved.version, resolved.source, resolved.locator = resolved.locked, "lockfile", str(root / resolved.lockfile)
    resolved.constraint = _python_constraint(root, distribution)
    if resolved.source == "unknown" and resolved.constraint:
        resolved.source, resolved.locator = "manifest", "pyproject.toml / requirements"
    return resolved


# --------------------------------------------------------------------------- #
# JavaScript / TypeScript
# --------------------------------------------------------------------------- #

def _js_locked(root: Path, package: str) -> tuple[str, str]:
    lock = root / "package-lock.json"
    if lock.is_file():
        data = _json(lock)
        entry = (data.get("packages") or {}).get(f"node_modules/{package}") or (data.get("dependencies") or {}).get(package)
        if isinstance(entry, dict) and entry.get("version"):
            return str(entry["version"]), "package-lock.json"
    escaped = re.escape(package)
    patterns = (("pnpm-lock.yaml", rf"^\s+['\"]?/?{escaped}@(\d[^:(\s'\"]*)"),
                ("yarn.lock", rf"^\"?{escaped}@[^\n]*:\n\s+version:?\s+\"?([^\"\n]+)"),
                ("bun.lock", rf"\"{escaped}\":\s*\[\s*\"{escaped}@(\d[^\"]*)\""))
    for name, pattern in patterns:
        if (root / name).is_file():
            match = re.search(pattern, _read(root / name, 5_000_000), re.MULTILINE)
            if match:
                return match.group(1).strip(), name
    return "", ""


def _resolve_js(root: Path, package: str, start: Path | None) -> ResolvedVersion:
    from engine.coding.assist.api.js_resolve import package_dir, package_version
    resolved = ResolvedVersion(package, "js")
    folder = package_dir(root, package, start)
    if folder is not None and package_version(folder):
        resolved.version, resolved.source = package_version(folder), "installed"
        resolved.locator, resolved.location = str(folder / "package.json"), str(folder)
    resolved.locked, resolved.lockfile = _js_locked(root, package)
    if not resolved.installed and resolved.locked:
        resolved.version, resolved.source, resolved.locator = resolved.locked, "lockfile", str(root / resolved.lockfile)
    manifest = _json(root / "package.json")
    for section in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies"):
        wanted = (manifest.get(section) or {}).get(package)
        if wanted:
            resolved.constraint = str(wanted)
            break
    if resolved.source == "unknown" and resolved.constraint:
        resolved.source, resolved.locator = "manifest", str(root / "package.json")
    return resolved


# --------------------------------------------------------------------------- #
# Rust and Go
# --------------------------------------------------------------------------- #

def cargo_dependencies(root: Path) -> dict[str, str]:
    """{crate name with _ : requirement} of Cargo.toml (dependencies, dev-, build- and workspace dependencies)."""
    cargo = _toml(root / "Cargo.toml") if (root / "Cargo.toml").is_file() else {}
    found: dict[str, str] = {}
    for table in (cargo, cargo.get("workspace") or {}):
        for section in ("dependencies", "dev-dependencies", "build-dependencies"):
            for name, spec in (table.get(section) or {}).items():
                found[name.replace("-", "_")] = str(spec.get("version", "") if isinstance(spec, dict) else spec)
    return found


def _resolve_rust(root: Path, package: str) -> ResolvedVersion:
    resolved = ResolvedVersion(package, "rust")
    wanted = package.replace("-", "_")
    for entry in _toml(root / "Cargo.lock").get("package") or [] if (root / "Cargo.lock").is_file() else []:
        if isinstance(entry, dict) and str(entry.get("name") or "").replace("-", "_") == wanted:
            resolved.version = resolved.locked = str(entry.get("version") or "")
            resolved.source, resolved.lockfile, resolved.locator = "lockfile", "Cargo.lock", str(root / "Cargo.lock")
            break
    resolved.constraint = cargo_dependencies(root).get(wanted, "")
    if resolved.source == "unknown" and resolved.constraint:
        resolved.source, resolved.locator = "manifest", str(root / "Cargo.toml")
    if resolved.version and (Path.home() / ".cargo" / "registry" / "src").is_dir():
        sources = sorted((Path.home() / ".cargo" / "registry" / "src").glob(f"*/{package}-{resolved.version}"))
        if sources:                                       # the crate's source of THAT version is on disk
            resolved.source, resolved.location = "installed", str(sources[0])
    return resolved


def go_requirements(root: Path) -> dict[str, str]:
    """{module path: version} of the go.mod require lines (single and block form)."""
    text = _read(root / "go.mod")
    return dict(re.findall(r"^\s*(?:require\s+)?([\w.~-]+\.[\w./~-]+)\s+(v[\w.+-]+)(?:\s*//.*)?$", text, re.MULTILINE))


def go_module_of(root: Path, import_path: str) -> str:
    """The required module that provides an import path (longest prefix), "" for the standard library / local code."""
    best = ""
    for module in go_requirements(root):
        if (import_path == module or import_path.startswith(module + "/")) and len(module) > len(best):
            best = module
    return best


def _resolve_go(root: Path, package: str) -> ResolvedVersion:
    resolved = ResolvedVersion(package, "go")
    module = go_module_of(root, package) or package
    version = go_requirements(root).get(module, "")
    if version:
        resolved.version = resolved.locked = version
        resolved.source, resolved.lockfile, resolved.locator = "lockfile", "go.mod", str(root / "go.mod")
        cache = Path(os.environ.get("GOMODCACHE") or Path.home() / "go" / "pkg" / "mod")
        escaped = re.sub(r"[A-Z]", lambda m: "!" + m.group(0).lower(), module)
        if (cache / f"{escaped}@{version}").is_dir():     # the module's source of THAT version is on disk
            resolved.source, resolved.location = "installed", str(cache / f"{escaped}@{version}")
        if not (root / "go.sum").is_file():
            resolved.notes.append("no go.sum: the module is not verified")
    return resolved


# --------------------------------------------------------------------------- #
# Public entry points
# --------------------------------------------------------------------------- #

def language_of(relative: str) -> str:
    suffix = Path(relative).suffix.lower()
    if suffix in PYTHON_SUFFIXES:
        return "python"
    if suffix in JS_SUFFIXES:
        return "js"
    return {".rs": "rust", ".go": "go"}.get(suffix, "")


def resolve_version(root: Path, package: str, language: str, python: str = "",
                    start: Path | None = None) -> ResolvedVersion:
    """The version of `package` the project's code runs with (offline; never raises)."""
    root = Path(root)
    try:
        if language == "python":
            return _resolve_python(root, package, python)
        if language == "js":
            return _resolve_js(root, package, start)
        if language == "rust":
            return _resolve_rust(root, package)
        if language == "go":
            return _resolve_go(root, package)
    except Exception as exc:                              # a help: an unreadable lockfile never breaks the turn
        return ResolvedVersion(package, language, notes=[f"version detection failed ({type(exc).__name__})"])
    return ResolvedVersion(package, language)


def versioned_doc_url(language: str, package: str, version: str, distribution: str = "") -> str:
    """The registry page of exactly this version ("" when the version is unknown)."""
    if not version:
        return ""
    if language == "python":
        return f"https://pypi.org/project/{distribution or package.split('.')[0]}/{version}/"
    if language == "js":
        return f"https://www.npmjs.com/package/{package}/v/{version}"
    if language == "rust":
        return f"https://docs.rs/{package.replace('_', '-')}/{version}"
    if language == "go":
        return f"https://pkg.go.dev/{package}@{version}"
    return ""


def environment_fingerprint(root: Path, python: str = "") -> str:
    """Hash of what decides the installed APIs: manifests, lockfiles, interpreter, installed-package folders."""
    root = Path(root)
    parts: list[str] = [python or "", platform.system(), platform.machine()]
    for name in ENV_FILES:
        try:
            stat = (root / name).stat()
            parts.append(f"{name}:{stat.st_mtime_ns}:{stat.st_size}")
        except OSError:
            parts.append(f"{name}:-")
    for site in python_sites(root, python):
        try:
            parts.append(f"{site}:{site.stat().st_mtime_ns}")
        except OSError:
            continue
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()[:16]
