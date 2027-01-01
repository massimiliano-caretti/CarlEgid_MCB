"""
Evidence ledger of a coding turn: what the code relies on about a dependency, for which version, from which source,
for which decision, and which executable check confirmed it (TODO I220 P1 f; docs/research/
2026-10-29-coding-agent-audit.md 3: the source linked to the code that uses it).

    missing information -> relevant source -> the dependency's resolved version (and lockfile) -> decision -> check

Each Evidence entry is one claim ("pandas.DataFrame.map exists and is called as written in pandas 2.2.1"):

  sources   what supports it, each with the version it applies to: installed_signature (lookup_api, the API card),
            source_file (the installed package's code), type_stub (.pyi / .d.ts), local_usage (another file of the
            project calls it), official_doc (a URL; tied to the version only when the URL names it)
  check     the executable check that ran the claim after the edit that introduced it: a type check or compile that
            really checks names (mypy, pyright, tsc, cargo check/build, go build/vet), a targeted run whose code
            names the symbol, or a test run that executed tests touching the package
  status    uncertain (no check yet: a source alone is not a check) | confirmed | contradicted (a check or the
            installed signature showed the name does not exist / the call is wrong)

Uncertain stays uncertain: the note to the model says it in those words, and the turn-end note asks the model to
either check the claim or present it as unverified. Following Anthropic's "Effective context engineering for AI agents"
(2025): lightweight identifiers (paths, versioned URLs) instead of copied pages, and notes persisted outside the context
window, here a per-project cache.

FactCache keeps the confirmed / contradicted facts across turns keyed by (language, package, version, environment
fingerprint, versions.environment_fingerprint): a changed manifest, lockfile, interpreter or installed-package folder
drops them, so a fact is never carried over to another version or environment. Uncertain facts are never cached.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger(__name__)

UNCERTAIN, CONFIRMED, CONTRADICTED = "uncertain", "confirmed", "contradicted"
CACHE_FORMAT = 1
MAX_ENTRIES = 40
MAX_CACHED_PACKAGES = 200
NOTE_TITLE = "[Evidence before relying on library calls]"
END_TITLE = "[Evidence still uncertain]"
# A check that really resolves names (a plain `python -m py_compile` or a linter does not)
NAME_CHECKS = re.compile(r"(?<![\w-])(?:mypy|pyright|basedpyright|pyre|tsc|vue-tsc|cargo\s+(?:check|build|clippy|test)|"
                         r"go\s+(?:build|vet|test)|javac|dotnet\s+build)(?![\w-])")
TARGETED_RUN = re.compile(r"(?<![\w-])(?:python[\d.]*|node|deno|bun|go\s+run|cargo\s+run|uv\s+run|npx\s+tsx)(?![\w-])")
ERROR_LINE = re.compile(r"AttributeError|has no attribute|unexpected keyword|got an unexpected|ImportError|"
                        r"cannot import name|ModuleNotFoundError|is not a function|has no exported member|"
                        r"does not exist on type|not found in|undefined: |cannot find|no method named|"
                        r"unresolved import|error\[E0\d+\]|TypeError", re.IGNORECASE)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class Source:
    kind: str                       # installed_signature | source_file | type_stub | local_usage | official_doc
    locator: str                    # path, "lookup_api name" or URL
    version: str = ""               # the version it applies to ("" = not tied to one)
    detail: str = ""                # signature line, "not tied to the installed version", ...
    content_hash: str = ""


@dataclass
class Check:
    kind: str                       # type_check | targeted_run | test | api_resolution
    command: str
    ok: bool
    generation: int = 0
    at: str = ""
    language: str = ""              # type checks: the language they check ("" = any)


@dataclass
class Evidence:
    claim: str
    package: str
    language: str
    symbol: str
    version: str = ""
    version_source: str = "unknown"            # versions.ResolvedVersion.source
    lockfile: str = ""
    decision: str = ""                         # what the claim is used for ("call it in app/report.py")
    used_by: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)       # why the claim needed evidence
    sources: list[Source] = field(default_factory=list)
    status: str = UNCERTAIN
    check: Check | None = None
    generation: int = 0                        # edits of the turn when the claim was made
    created: str = ""
    cached: bool = False                       # carried over from a previous turn (same version and environment)
    typed: bool = False                        # the package ships types (py.typed / .pyi / .d.ts; Rust and Go always):
                                               # only then can a type check confirm the claim

    def __post_init__(self) -> None:
        self.created = self.created or _now()

    @property
    def attribute(self) -> str:
        return re.split(r"[./:]", self.symbol)[-1]

    def to_dict(self) -> dict:
        return asdict(self)


def claim_text(symbol: str, package: str, version: str) -> str:
    return f"{symbol} exists and is called as written in {package} {version or '(version unknown)'}"


class EvidenceLedger:
    """The claims of one turn (in order), with their sources and checks."""

    def __init__(self) -> None:
        self.entries: list[Evidence] = []
        self.end_noted = False
        self.noted: set[tuple[str, str]] = set()      # (package, symbol) already shown in an edit note

    def find(self, package: str, symbol: str) -> Evidence | None:
        return next((e for e in self.entries if e.package == package and e.symbol == symbol), None)

    def add(self, entry: Evidence) -> Evidence:
        """The existing entry for the same (package, symbol) gains the new file; else the entry is added."""
        known = self.find(entry.package, entry.symbol)
        if known is not None:
            for user in entry.used_by:
                if user not in known.used_by:
                    known.used_by.append(user)
            if known.status == CONFIRMED and entry.generation > known.generation and not known.cached:
                known.generation = entry.generation      # new code using it after the check: the check is still valid
            return known
        if len(self.entries) < MAX_ENTRIES:
            self.entries.append(entry)
        return entry

    def for_package(self, package: str) -> list[Evidence]:
        return [e for e in self.entries if e.package == package]

    def open_entries(self) -> list[Evidence]:
        return [e for e in self.entries if e.status != CONFIRMED]

    def attach_source(self, package: str, source: Source, symbol: str = "") -> list[Evidence]:
        """The source supports the entries of the package (only the named symbol's when one is given)."""
        touched = []
        for entry in self.for_package(package):
            if symbol and not (entry.symbol == symbol or entry.symbol.endswith("." + symbol.rsplit(".", 1)[-1])
                               or symbol.startswith(entry.symbol + ".") or entry.symbol.startswith(symbol + ".")):
                continue
            if all((s.kind, s.locator) != (source.kind, source.locator) for s in entry.sources):
                entry.sources.append(source)
            touched.append(entry)
        return touched

    def contradict(self, entry: Evidence, check: Check) -> None:
        entry.status, entry.check = CONTRADICTED, check

    def link_check(self, check: Check, output: str = "", code: str = "", packages: set[str] | None = None) -> list[Evidence]:
        """
        A check that ran after some edits: a failure naming an entry's symbol contradicts it; a success confirms the
        entries it covers (type checks: every entry of the check's language family; targeted runs: the entries whose
        symbol the run's code names; tests: the entries of the packages the tests touch). A type check confirms only
        the entries of its language whose package ships types: an untyped library is `Any` to mypy, so its success
        proves nothing about the names. Returns the changed entries.
        """
        changed = []
        lines = [line for line in (output or "").splitlines() if ERROR_LINE.search(line)]
        for entry in self.entries:
            if entry.generation > check.generation:
                continue                                     # written after the check started
            attribute = entry.attribute
            if not check.ok and any(re.search(rf"(?<![\w$]){re.escape(attribute)}(?![\w$])", line) for line in lines):
                self.contradict(entry, check)
                changed.append(entry)
                continue
            if not check.ok or entry.status == CONFIRMED:
                continue
            covered = (check.kind == "type_check" and entry.typed and check.language in ("", entry.language)
                       or (check.kind == "targeted_run" and re.search(rf"(?<![\w$]){re.escape(attribute)}\s*\(", code or ""))
                       or (check.kind == "test" and packages is not None and entry.package in packages))
            if covered and entry.status == UNCERTAIN:
                entry.status, entry.check = CONFIRMED, check
                changed.append(entry)
        return changed

    # ------------------------------------------------------------------ #
    # Notes to the model
    # ------------------------------------------------------------------ #

    @staticmethod
    def _line(entry: Evidence) -> str:
        status = entry.status.upper()
        if entry.status == CONFIRMED and entry.check:
            status += f" by `{entry.check.command[:80]}`" + (" (earlier turn, same version and environment)"
                                                           if entry.cached else "")
        elif entry.status == CONTRADICTED and entry.check:
            status += f" by `{entry.check.command[:80]}`: the name or the call is wrong for this version"
        elif entry.sources:
            status += " (a source was read, no check has run it yet)"
        text = f"  - {status}: {entry.claim}"
        if entry.reasons:
            text += f" [{'; '.join(entry.reasons)}]"
        return text

    def edit_note(self, entries: list[Evidence], versions: dict[str, object], places: dict[str, list[str]]) -> str:
        """The nudge after an edit: per package its resolved version, the claims and where to establish them."""
        if not entries:
            return ""
        lines = [NOTE_TITLE + " The code you just wrote relies on library APIs you may not know for the version "
                 "this project uses. Each claim stays UNCERTAIN until a source for THAT version supports it and a check "
                 "runs it:"]
        for package in dict.fromkeys(e.package for e in entries):
            resolved = versions.get(package)
            label = resolved.label() if hasattr(resolved, "label") else package
            lines.append(f"- {label}")
            lines += [self._line(e) for e in entries if e.package == package]
            if places.get(package):
                lines.append("  sources for this version: " + "; ".join(places[package]))
        lines.append("Establish each one (lookup_api, the installed source or its type stubs, the docs of THIS "
                     "version), then run a check that exercises the call (a type check, a compile that resolves "
                     "names, a targeted run or a test). Until then do not present it as fact.")
        return "\n".join(lines)

    def end_note(self) -> str:
        """Once per turn, at the final answer: the claims still uncertain or contradicted ("" when none)."""
        if self.end_noted:
            return ""
        pending = [e for e in self.open_entries() if not e.cached]
        if not pending:
            return ""
        self.end_noted = True
        return "\n".join([END_TITLE + " These library facts your code relies on were not confirmed by a check:",
                          *[self._line(e) for e in pending],
                          "Run a check that exercises them now, or say in your answer that they are unverified "
                          "(and fix the contradicted ones)."])

    def summary(self) -> dict:
        counts = {UNCERTAIN: 0, CONFIRMED: 0, CONTRADICTED: 0}
        for entry in self.entries:
            counts[entry.status] = counts.get(entry.status, 0) + 1
        return {"entries": [e.to_dict() for e in self.entries], "counts": counts}


# --------------------------------------------------------------------------- #
# Cache across turns
# --------------------------------------------------------------------------- #

class FactCache:
    """Confirmed / contradicted facts per (language, package) for ONE version and environment fingerprint."""

    def __init__(self, path: Path | None) -> None:
        self.path = Path(path) if path else None
        self._lock = threading.Lock()
        self._data: dict | None = None

    def _load(self) -> dict:
        if self._data is None:
            data: dict = {}
            if self.path is not None and self.path.is_file():
                try:
                    data = json.loads(self.path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    data = {}
            if not isinstance(data, dict) or data.get("format") != CACHE_FORMAT:
                data = {"format": CACHE_FORMAT, "packages": {}}
            self._data = data
        return self._data

    @staticmethod
    def _key(language: str, package: str) -> str:
        return f"{language}:{package}"

    def lookup(self, language: str, package: str, version: str, fingerprint: str) -> dict[str, dict]:
        """{symbol: fact} valid for this version and environment; a stale record is dropped (invalidation)."""
        with self._lock:
            packages = self._load()["packages"]
            record = packages.get(self._key(language, package))
            if not record:
                return {}
            if record.get("version") != version or record.get("fingerprint") != fingerprint or not version:
                packages.pop(self._key(language, package), None)
                return {}
            return dict(record.get("facts") or {})

    def remember(self, entry: Evidence, fingerprint: str) -> None:
        if entry.status == UNCERTAIN or not entry.version or entry.cached:
            return
        with self._lock:
            packages = self._load()["packages"]
            key = self._key(entry.language, entry.package)
            record = packages.get(key)
            if not record or record.get("version") != entry.version or record.get("fingerprint") != fingerprint:
                record = packages[key] = {"version": entry.version, "fingerprint": fingerprint, "facts": {}}
            record["facts"][entry.symbol] = {
                "status": entry.status, "claim": entry.claim, "at": _now(),
                "check": asdict(entry.check) if entry.check else None,
                "sources": [asdict(s) for s in entry.sources[:4]]}
            while len(packages) > MAX_CACHED_PACKAGES:
                packages.pop(next(iter(packages)))

    def save(self) -> None:
        if self.path is None or self._data is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(json.dumps(self._data, indent=1, sort_keys=True), encoding="utf-8")
            temporary.replace(self.path)
        except OSError as exc:
            logger.debug("Evidence cache not saved: %s", exc)


def cached_entry(fact: dict, package: str, language: str, symbol: str, version: str, version_source: str) -> Evidence:
    """An Evidence rebuilt from a cached fact (marked cached: it is not this turn's work)."""
    check = fact.get("check") or None
    return Evidence(claim=str(fact.get("claim") or claim_text(symbol, package, version)), package=package,
                    language=language, symbol=symbol, version=version, version_source=version_source,
                    status=str(fact.get("status") or UNCERTAIN), cached=True,
                    check=Check(**check) if isinstance(check, dict) else None,
                    sources=[Source(**s) for s in fact.get("sources") or [] if isinstance(s, dict)])
