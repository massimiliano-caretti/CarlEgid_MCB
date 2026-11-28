"""
Agent-loop wiring of the evidence ledger (agent.evidence_ledger, OFF by default: with it off nothing here runs and
the prompts are byte-identical; the knowledge-cutoff note stays as before).

On, per coding turn with an open project (one call from project_knowledge.observe_call per tool call):

  edit adding external calls   the calls the edit introduces (Python / JS: cutoff.external_calls; Go: go.mod
                               modules; Rust: Cargo.toml crates), the version each resolves to (versions.py,
                               offline), and a claim per symbol that needs evidence: not used elsewhere in the
                               project, installed after the model's training cutoff (an install date: a reason for a
                               prudent check, not proof that the API changed), installed version differing from the
                               lockfile, or not installed at all. Facts already confirmed for the same version and
                               environment (FactCache) are not asked again. One note replaces the cutoff note.
  lookup_api / read_file /     sources of the open claims: the installed signature, the installed source or its
  fetch_webpage / API card     type stubs, a doc page (tied to the version only when its URL names it)
  run_tests / run_shell /      the checks: a type check or compile that resolves names, a targeted run naming the
  run_python                   symbol, a test run touching the package; a failure naming the symbol contradicts it
  final answer                 one note when claims are still uncertain or contradicted (turn_end), then the turn
                               ends normally; confirmed and contradicted facts are saved for the next turns

No subprocess, no model call, no network; never raises into the tool call.
"""

from __future__ import annotations

import hashlib
import logging
import re
from datetime import date
from pathlib import Path

from engine.coding.knowledge.base import _read
from engine.coding.knowledge.cutoff import (added_text, external_calls, model_cutoff, removed_text, symbol_known)
from engine.coding.knowledge.evidence_ledger import (
    CONFIRMED, CONTRADICTED, NAME_CHECKS, TARGETED_RUN, Check, Evidence, EvidenceLedger, FactCache, Source,
    cached_entry, claim_text)
from engine.coding.knowledge.versions import (
    ResolvedVersion, cargo_dependencies, environment_fingerprint, go_module_of, language_of, resolve_version,
    versioned_doc_url)

logger = logging.getLogger(__name__)

STATE_ATTRIBUTE = "_evidence_ledger"
EDIT_TOOLS = {"edit_file", "multi_edit", "write_file"}
SHELL_TOOLS = {"run_shell", "shell_session"}
PYTHON_TOOLS = {"run_python", "python_session"}
EXIT_CODE = re.compile(r"Exit code: (-?\d+)")
RUST_PRELUDE = {"std", "core", "alloc", "crate", "self", "super", "proc_macro", "test"}
CHECK_LANGUAGES = (("python", r"mypy|pyright|basedpyright|pyre"), ("js", r"tsc|vue-tsc"), ("rust", r"cargo"),
                   ("go", r"\bgo\s"), ("jvm", r"javac"), ("dotnet", r"dotnet"))
MAX_SELECTION_FILES = 20


class TurnEvidence:
    """The ledger of one agent loop (one turn) and what it needs to resolve versions and cache facts."""

    def __init__(self, root: Path, python: str, cache: FactCache, cutoff: date | None) -> None:
        self.root = Path(root)
        self.python = python
        self.cache = cache
        self.cutoff = cutoff
        self.ledger = EvidenceLedger()
        self.generation = 0
        self.versions: dict[str, ResolvedVersion] = {}
        self._fingerprint = ""

    def fingerprint(self, refresh: bool = False) -> str:
        if refresh or not self._fingerprint:
            self._fingerprint = environment_fingerprint(self.root, self.python)
        return self._fingerprint


def cache_path(data_dir: Path, root: Path) -> Path:
    digest = hashlib.sha256(str(Path(root).resolve()).encode("utf-8")).hexdigest()[:16]
    return Path(data_dir) / "coding_evidence" / f"{digest}.json"


def _state(loop, root: Path, settings) -> TurnEvidence:
    state = loop.__dict__.get(STATE_ATTRIBUTE)
    if state is None:
        from engine.coding.strategies.test_runner import project_python
        python = project_python(Path(root), str(getattr(settings, "python_executable", "") or ""))
        data_dir = getattr(getattr(getattr(loop._services, "settings", None), "paths", None), "data_dir", None)
        cache = FactCache(cache_path(Path(data_dir), root) if data_dir else None)
        cutoff = model_cutoff(getattr(settings, "model_knowledge_cutoffs", None),
                              getattr(getattr(loop, "_ctx", None), "model_name", ""))
        state = loop.__dict__[STATE_ATTRIBUTE] = TurnEvidence(Path(root), python, cache, cutoff)
    return state


# --------------------------------------------------------------------------- #
# Calls an edit adds (Go and Rust next to cutoff.external_calls)
# --------------------------------------------------------------------------- #

def _go_calls(root: Path, added: str, full_text: str) -> dict[str, set[str]]:
    imports: dict[str, str] = {}
    for block in re.findall(r"import\s*\(([^)]*)\)", full_text or added) + re.findall(r"^import\s+(.+)$", full_text or added, re.M):
        for alias, path in re.findall(r"(?:(\w+)\s+)?\"([^\"]+)\"", block):
            imports[alias or path.rstrip("/").split("/")[-1]] = path
    found: dict[str, set[str]] = {}
    for alias, path in imports.items():
        if not go_module_of(root, path):
            continue                                       # standard library or the project's own packages
        for name in re.findall(rf"(?<![\w.]){re.escape(alias)}\.([A-Z]\w*)\s*[({{]", added):
            found.setdefault(path, set()).add(f"{path}.{name}")
    return found


def _rust_calls(root: Path, added: str) -> dict[str, set[str]]:
    crates = cargo_dependencies(root)
    found: dict[str, set[str]] = {}
    for crate, rest in re.findall(r"(?<![\w:])([a-z_]\w*)::([\w:]+)", added):
        if crate in RUST_PRELUDE or crate not in crates:
            continue
        symbol = f"{crate}::{rest.rstrip(':')}"
        if "::" in symbol:
            found.setdefault(crate, set()).add(symbol)
    return found


def added_dependency_calls(root: Path, relative: str, added: str, full_text: str, removed: str) -> dict[str, set[str]]:
    language = language_of(relative)
    if language in ("python", "js"):
        return external_calls(root, relative, added, full_text, removed)
    if language == "go":
        return _go_calls(root, added, full_text)
    if language == "rust":
        return _rust_calls(root, added)
    return {}


# --------------------------------------------------------------------------- #
# Claims of an edit
# --------------------------------------------------------------------------- #

def _typed_sources(root: Path, resolved: ResolvedVersion) -> list[Source]:
    found: list[Source] = []
    location = Path(resolved.location) if resolved.location else None
    if location is None:
        return found
    if resolved.language == "python" and location.is_dir():
        stubs = next(iter(location.glob("*.pyi")), None)
        if (location / "py.typed").is_file() or stubs is not None:
            found.append(Source("type_stub", str(stubs or location / "py.typed"), resolved.version))
    elif resolved.language == "js":
        from engine.coding.assist.api.js_resolve import dts_entries
        entries = dts_entries(root, resolved.package, resolved.package)
        if entries:
            found.append(Source("type_stub", str(entries[0]), resolved.version))
    return found


def _reasons(state: TurnEvidence, resolved: ResolvedVersion, known: bool) -> list[str]:
    reasons = []
    if not known:
        reasons.append("not used anywhere else in the project")
    if not resolved.installed:
        reasons.append("not installed here: its API cannot be read and no check can run it")
    elif resolved.locked and resolved.version and resolved.locked != resolved.version:
        reasons.append(f"installed {resolved.version} but {resolved.lockfile} pins {resolved.locked}")
    if resolved.installed and resolved.locator and state.cutoff:
        try:
            installed = date.fromtimestamp(Path(resolved.locator).stat().st_mtime)
        except OSError:
            installed = None
        if installed and installed > state.cutoff:
            reasons.append(f"installed on {installed.isoformat()}, after your training data ({state.cutoff.isoformat()}): "
                           "the API may be newer than you know (install date, not release date)")
    return reasons


def edit_claims(state: TurnEvidence, relative: str, added: str, full_text: str, removed: str) -> str:
    """Claims for the external calls an edit adds; the note for the new ones ("" when nothing needs evidence)."""
    calls = added_dependency_calls(state.root, relative, added, full_text, removed)
    if not calls:
        return ""
    state.generation += 1
    language = language_of(relative)
    fingerprint = state.fingerprint(refresh=True)
    new: list[Evidence] = []
    places: dict[str, list[str]] = {}
    for package, symbols in sorted(calls.items()):
        resolved = state.versions.get(package) or resolve_version(state.root, package, language, state.python,
                                                                    state.root / relative)
        state.versions[package] = resolved
        facts = state.cache.lookup(language, package, resolved.version, fingerprint) if resolved.installed else {}
        typed = _typed_sources(state.root, resolved)
        for symbol in sorted(symbols):
            fact = facts.get(symbol)
            if fact and fact.get("status") == CONFIRMED:
                state.ledger.add(cached_entry(fact, package, language, symbol, resolved.version, resolved.source))
                continue                                     # confirmed for this version and environment: not asked again
            reasons = _reasons(state, resolved, symbol_known(state.root, relative, package, symbol))
            if fact and fact.get("status") == CONTRADICTED:
                reasons.insert(0, "contradicted in an earlier turn for this same version")
            if not reasons:
                continue
            entry = state.ledger.add(Evidence(
                claim=claim_text(symbol, package, resolved.version), package=package, language=language, symbol=symbol,
                version=resolved.version, version_source=resolved.source, lockfile=resolved.lockfile,
                decision=f"called by the code written in {relative}", used_by=[relative], reasons=reasons,
                generation=state.generation,
                typed=bool(typed) or language in ("rust", "go")))
            if (package, symbol) not in state.ledger.noted and entry.status != CONFIRMED:
                state.ledger.noted.add((package, symbol))
                new.append(entry)
        if any(e.package == package for e in new):
            where = []
            if resolved.location:
                where.append(f"installed source {resolved.location}")
            where += [f"type stubs {s.locator}" for s in typed]
            url = versioned_doc_url(language, package, resolved.version, resolved.distribution)
            if url:
                where.append(f"docs of this version {url}")
            places[package] = where
    return state.ledger.edit_note(new, state.versions, places)


# --------------------------------------------------------------------------- #
# Sources and checks
# --------------------------------------------------------------------------- #

def _remember(state: TurnEvidence, entries: list[Evidence]) -> None:
    if not entries:
        return
    fingerprint = state.fingerprint()
    for entry in entries:
        if entry.version_source == "installed":
            state.cache.remember(entry, fingerprint)
    state.cache.save()


def harvest_api_cards(state: TurnEvidence, loop) -> None:
    """The API card's resolution (assist ApiCache, imported in the sandbox) as installed-signature sources."""
    cache = getattr(getattr(loop, "assist", None), "api_cache", None)
    results = getattr(cache, "results", None)
    if not results or not state.ledger.entries:
        return
    by_symbol = {info.name: info for info in list(results.values())}
    changed = []
    for entry in state.ledger.open_entries():
        info = by_symbol.get(entry.symbol.replace("::", "."))
        if info is None:
            continue
        if info.status == "missing" or info.bad_keywords:
            detail = f"keywords not accepted: {', '.join(info.bad_keywords)}" if info.bad_keywords else "does not exist"
            entry.sources.append(Source("installed_signature", f"API card {info.name}", info.version or entry.version,
                                        detail))
            if entry.status != CONTRADICTED:
                state.ledger.contradict(entry, Check("api_resolution", f"API card: {info.name} {detail}", False,
                                                     state.generation))
                changed.append(entry)
        elif info.status == "ok" and info.signature:
            state.ledger.attach_source(entry.package, Source("installed_signature", f"API card {info.name}",
                                                             info.version or entry.version, info.signature[:160]),
                                       entry.symbol)
    _remember(state, changed)


def _packages_of_files(state: TurnEvidence, files: list[str]) -> set[str]:
    packages = {e.package for e in state.ledger.entries}
    if not files:
        return packages                                     # the whole suite: every package the code uses
    touched = set()
    for name in files[:MAX_SELECTION_FILES]:
        path = Path(name.split("::")[0])
        text = _read(path if path.is_absolute() else state.root / path, 200_000)
        touched |= {p for p in packages if p.split("/")[-1].split(".")[0] in text}
    return touched


def _shell_check(state: TurnEvidence, command: str, output: str, ok: bool) -> tuple[Check | None, set[str] | None]:
    if NAME_CHECKS.search(command):
        language = next((lang for lang, pattern in CHECK_LANGUAGES if re.search(pattern, command)), "")
        if re.search(r"(?<![\w-])(?:cargo\s+test|go\s+test)", command):
            return Check("test", command[:300], ok, state.generation, language=language), \
                {e.package for e in state.ledger.entries if e.language == language}
        return Check("type_check", command[:300], ok, state.generation, language=language), None
    from engine.coding.verification.loop_hooks import classify_shell_run, run_counts
    if classify_shell_run(command).kind == "test":
        counts = run_counts(output)
        if not counts or not sum(int(counts.get(k) or 0) for k in ("passed", "failed", "errors")):
            return None, None                                # no test counted: proves nothing
        files = [w for w in command.split() if re.search(r"\.(?:py|[cm]?[jt]sx?)(?:::|$)", w)]
        return Check("test", command[:300], ok, state.generation), _packages_of_files(state, files)
    if TARGETED_RUN.search(command):
        return Check("targeted_run", command[:300], ok, state.generation), None
    return None, None


def observe_source_or_check(state: TurnEvidence, call: dict, result) -> None:
    name = call.get("name")
    arguments = call.get("arguments") or {}
    output = str(getattr(result, "output", "") or "")
    ok = bool(getattr(result, "ok", False))
    changed: list[Evidence] = []
    if name == "lookup_api":
        symbol = str(arguments.get("name") or "")
        package = symbol.split(".")[0]
        # a missing attribute contradicts the name and what is under it; "No module" may only mean that lookup_api's
        # interpreter is not the project's: a source detail, not a contradiction
        if not ok and re.search(r"has no attribute|cannot import name", output, re.I):
            for entry in state.ledger.attach_source(package, Source("installed_signature", f"lookup_api {symbol}",
                                                                    detail=output[:160]), symbol):
                if entry.symbol == symbol or entry.symbol.startswith(symbol + "."):
                    state.ledger.contradict(entry, Check("api_resolution", f"lookup_api {symbol}", False,
                                                         state.generation))
                    changed.append(entry)
        elif not ok:
            state.ledger.attach_source(package, Source("installed_signature", f"lookup_api {symbol}",
                                                       detail="not resolved: " + output[:120]), symbol)
        elif ok:
            version = re.search(r"version ([\w.+-]+)\)", output.splitlines()[0] if output else "")
            signature = next((line for line in output.splitlines() if line.startswith("Signature:")), "")
            state.ledger.attach_source(package, Source("installed_signature", f"lookup_api {symbol}",
                                                       version.group(1) if version else "", signature[:160]), symbol)
    elif name in ("read_file", "inspect_file", "file_outline"):
        raw = str(arguments.get("path") or arguments.get("file_path") or "")
        digest = hashlib.sha256(output[:200_000].encode("utf-8", "replace")).hexdigest()[:16]
        for package, resolved in state.versions.items():
            inside = resolved.location and raw.startswith(resolved.location) or f"node_modules/{package}/" in raw
            if inside:
                kind = "type_stub" if raw.endswith((".pyi", ".d.ts", ".d.mts", ".d.cts")) else "source_file"
                state.ledger.attach_source(package, Source(kind, raw, resolved.version, content_hash=digest))
    elif name == "fetch_webpage" and ok:
        url = str(arguments.get("url") or "")
        for package, resolved in state.versions.items():
            names = {package.lower(), (resolved.distribution or package).lower()}
            if any(n and n in url.lower() for n in names):
                tied = bool(resolved.version) and resolved.version in url
                state.ledger.attach_source(package, Source(
                    "official_doc", url[:300], resolved.version if tied else "",
                    "" if tied else f"not tied to version {resolved.version or '?'}: check it applies"))
    elif name == "run_tests":
        record = getattr(result, "test_record", None)
        if record is not None and getattr(record, "executed", 0):
            check = Check("test", str(getattr(record, "command", "run_tests"))[:300], bool(record.ok), state.generation)
            files = [] if getattr(record, "full_suite", False) else list(getattr(record, "selection", []) or [])
            changed = state.ledger.link_check(check, output, packages=_packages_of_files(state, files))
    elif name in SHELL_TOOLS:
        command = str(arguments.get("command") or "")
        match = EXIT_CODE.search(output)
        passed = int(match.group(1)) == 0 if match else ok
        check, packages = _shell_check(state, command, output, passed)
        if check is not None:
            changed = state.ledger.link_check(check, output, code=command, packages=packages)
    elif name in PYTHON_TOOLS:
        code = str(arguments.get("code") or "")
        check = Check("targeted_run", f"{name}: {code.strip().splitlines()[0][:80] if code.strip() else ''}", ok,
                      state.generation, language="python")
        changed = state.ledger.link_check(check, output, code=code)
    _remember(state, changed)


# --------------------------------------------------------------------------- #
# Entry points (project_knowledge.observe_call, the agent loop's final answer)
# --------------------------------------------------------------------------- #

def observe(loop, call: dict, result, root: Path, settings, path: Path | None) -> str:
    """Bookkeeping of one tool call; the note for an edit that adds claims ("" otherwise). Never raises."""
    try:
        if call.get("name") not in EDIT_TOOLS and STATE_ATTRIBUTE not in loop.__dict__:
            return ""                                        # no claim yet in this turn: nothing to source or check
        state = _state(loop, root, settings)
        harvest_api_cards(state, loop)
        if call.get("name") in EDIT_TOOLS:
            if not getattr(result, "ok", False) or path is None or not path.is_file():
                return ""
            relative = path.relative_to(Path(root).resolve()).as_posix()
            return edit_claims(state, relative, added_text(call), _read(path, 500_000), removed_text(call))
        if state.ledger.entries:
            observe_source_or_check(state, call, result)
    except Exception as exc:                              # a help: never breaks the tool call
        logger.debug("Evidence ledger hook failed for %s: %s", call.get("name"), exc)
    return ""


def turn_end(loop) -> bool:
    """At the final answer: one note when claims are still open (True: the model reads it before ending)."""
    state: TurnEvidence | None = loop.__dict__.get(STATE_ATTRIBUTE)
    if state is None or not state.ledger.entries:
        return False
    try:
        harvest_api_cards(state, loop)
        state.cache.save()
        recorder = getattr(loop, "task_recorder", None)
        counts = state.ledger.summary()["counts"]
        if recorder is not None and not state.ledger.end_noted:
            recorder.decision("evidence", ", ".join(f"{k} {v}" for k, v in counts.items()),
                              entries=[e.claim for e in state.ledger.entries][:10])
        note = state.ledger.end_note()
        if note:
            loop.add_note(note)
            return True
    except Exception as exc:
        logger.debug("Evidence ledger turn end failed: %s", exc)
    return False
