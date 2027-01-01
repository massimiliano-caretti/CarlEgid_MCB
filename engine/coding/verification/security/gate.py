"""
The SecurityGate: orchestration of the secrets, SAST, dependency audit and license checks of a coding turn.
"""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Callable, Iterable

from engine.coding.verification.check_status import TIMEOUT_REASON, timed_out
from engine.coding.verification.security.common import (
    MAX_FILE_BYTES,
    MAX_FILES,
    MIN_TOOL_S,
    NO_COLOR_ENV,
    SKIPPED_DIRS,
    STANDARD,
    THOROUGH,
    TOOL_TIMEOUT_S,
    Executor,
    _json_in,
    _read,
    _relative_in,
)
from engine.coding.verification.security.dependencies import (
    CARGO,
    GEM,
    GO,
    NPM,
    NUGET,
    PYPI,
    is_manifest,
    new_dependencies,
    normalize_name,
    project_dependencies,
)
from engine.coding.verification.security.licenses import (
    DEFAULT_LICENSE_ALLOW,
    PYTHON_LICENSES_SCRIPT,
    LicenseRow,
    cargo_license,
    license_verdict,
    npm_license,
)
from engine.coding.verification.security.outcome import SecurityOutcome
from engine.coding.verification.security.sast import (
    PY_SUFFIXES,
    SastIssue,
    builtin_sast,
    diff_issues,
    parse_bandit,
    parse_semgrep,
    semgrep_config,
)
from engine.coding.verification.security.secret_scan import (
    SecretHit,
    _fingerprint,
    is_env_file,
    is_fixture_path,
    is_gitignored,
    mask,
    scan_secrets,
)
from engine.coding.verification.security.vulnerabilities import (
    NETWORK_FAILURE,
    parse_bundle_audit,
    parse_cargo_audit,
    parse_dotnet,
    parse_govulncheck,
    parse_npm_audit,
    parse_pip_audit,
    parse_safety,
)

# --------------------------------------------------------------------------- #
# The gate
# --------------------------------------------------------------------------- #

class SecurityGate:
    def __init__(self, root: Path, *, level: str = STANDARD, python: str = "", executor: Executor | None = None,
                 work_dir: Path | None = None, license_allow: Iterable[str] | None = None,
                 license_blocking: bool = False, external_secret_tools: bool = True):
        self.root = Path(root).resolve()
        self.level = level
        self.python = python or sys.executable
        self.executor = executor
        self.work_dir = Path(work_dir) if work_dir else self.root / ".carlegid-security"
        self.license_allow = tuple(license_allow) if license_allow else DEFAULT_LICENSE_ALLOW
        self.license_blocking = license_blocking
        self.external_secret_tools = external_secret_tools
        self._counter = 0

    # ------------------------------------------------------------------ helpers
    async def _execute(self, command: list[str], cwd: Path, timeout: float, env: dict[str, str] | None = None) -> tuple[int, str]:
        if self.executor is not None:
            return await self.executor(command, cwd, timeout, {**NO_COLOR_ENV, **(env or {})})
        from engine.tools.code.execution import run_process
        return await run_process(command, cwd, timeout, extra_env={**NO_COLOR_ENV, **(env or {})})

    def tool(self, name: str) -> str | None:
        """An installed executable (next to the project's Python first; never installed)."""
        for base in filter(None, (self.python, sys.executable)):
            for candidate in (Path(base).parent / name, Path(base).parent / f"{name}.exe"):
                if candidate.is_file():
                    return str(candidate)
        return shutil.which(name)

    def _folder(self, label: str) -> Path:
        self._counter += 1
        folder = self.work_dir / "security" / f"{label}-{self._counter}"
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def _write_copy(self, label: str, files: dict[str, str]) -> Path:
        folder = self._folder(label)
        for relative, text in files.items():
            target = folder / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        return folder

    async def _run_tool(self, outcome: SecurityOutcome, area: str, name: str, command: list[str], cwd: Path,
                        allowance: Callable[[], float], charge: Callable[[float], None]) -> tuple[int, str] | None:
        timeout = min(TOOL_TIMEOUT_S, allowance())
        if timeout < MIN_TOOL_S:
            outcome.note_not_run(f"{area}: {name}", "no time left in the verification budget", name)
            return None
        started = time.monotonic()
        try:
            code, output = await self._execute(command, cwd, timeout)
        except Exception as exc:                              # a broken tool never breaks the verification
            outcome.note_not_run(f"{area}: {name}", f"{type(exc).__name__}: {exc}"[:200], name)
            return None
        finally:
            charge(time.monotonic() - started)
        if timed_out(code, output):
            outcome.note_not_run(f"{area}: {name}", f"{TIMEOUT_REASON} {timeout:.0f} s", name)
            return None
        return code, output

    # ------------------------------------------------------------------ entry point
    async def check(self, changes: dict[str, str | None], *, allowance: Callable[[], float] = lambda: TOOL_TIMEOUT_S,
                    charge: Callable[[float], None] = lambda seconds: None) -> SecurityOutcome:
        """changes: relative path -> original content (None = new file) of the files changed in the turn."""
        started = time.monotonic()
        outcome = SecurityOutcome()
        current: dict[str, str] = {}
        for relative in list(changes)[:MAX_FILES * 2]:
            if set(Path(relative).parts[:-1]) & SKIPPED_DIRS:
                continue
            path = self.root / relative
            try:
                if path.is_file() and path.stat().st_size <= MAX_FILE_BYTES:
                    text = _read(path)
                    if text is not None:
                        current[relative] = text
            except OSError:
                continue
        await self._secrets(outcome, changes, current, allowance, charge)
        manifests_changed = any(is_manifest(r) for r in changes)
        if self.level in (STANDARD, THOROUGH):
            await self._sast(outcome, changes, current, allowance, charge)
            if manifests_changed or self.level == THOROUGH:
                await self._dependencies(outcome, changes, allowance, charge)
        if manifests_changed or self.level == THOROUGH:
            await self._licenses(outcome, changes, allowance, charge)
        outcome.duration_s = time.monotonic() - started
        return outcome

    # ------------------------------------------------------------------ secrets
    async def _secrets(self, outcome: SecurityOutcome, changes: dict[str, str | None], current: dict[str, str],
                       allowance, charge) -> None:
        outcome.mark("secrets")
        before: Counter = Counter()
        for relative, original in changes.items():
            if original:
                before.update(hit.fingerprint for hit in scan_secrets(original, relative))
        found: list[SecretHit] = []
        for relative, text in current.items():
            found += scan_secrets(text, relative)
        found += await self._external_secrets(outcome, changes, current, allowance, charge)
        seen: set[tuple[str, int]] = set()
        for hit in found:
            # an external tool's hit on a line the built-in rules already reported is the same secret; the built-in
            # hits never overlap, so two of them on one line are two secrets (one may be new, the other pre-existing)
            if hit.source != "builtin" and (hit.file, hit.line) in seen:
                continue
            seen.add((hit.file, hit.line))
            if before[hit.fingerprint] > 0:
                before[hit.fingerprint] -= 1
                outcome.secrets_pre_existing += 1
                continue
            if is_env_file(hit.file) and await asyncio.to_thread(is_gitignored, self.root, hit.file):
                hit.allowed = "gitignored env file"
            outcome.secrets.append(hit)
        for source, name in (("builtin", "secrets"), ("gitleaks", "gitleaks"), ("trufflehog", "trufflehog")):
            if name in outcome.checked:
                outcome.mark(name, any(h.source == source and not h.allowed for h in outcome.secrets))

    async def _external_secrets(self, outcome, changes, current, allowance, charge) -> list[SecretHit]:
        """gitleaks / trufflehog on a copy of the changed files: only hits on lines changed in the turn."""
        if not self.external_secret_tools or not current:
            return []
        gitleaks, trufflehog = self.tool("gitleaks"), self.tool("trufflehog")
        if not gitleaks and not trufflehog:
            outcome.note_missing("gitleaks or trufflehog")       # the built-in rules still ran
            return []
        from engine.coding.verification.coverage import changed_lines

        changed = {r: set(changed_lines(changes.get(r), text)) for r, text in current.items()}
        folder = self._write_copy("secrets", {r: t for r, t in current.items() if not is_fixture_path(r)})
        hits: list[SecretHit] = []
        try:
            if gitleaks:
                report = folder.parent / f"gitleaks-{self._counter}.json"
                ran = await self._run_tool(outcome, "secrets", "gitleaks",
                                           [gitleaks, "detect", "--no-git", "--no-banner", "--redact", "--exit-code", "0",
                                            "--source", str(folder), "--report-format", "json", "--report-path", str(report)],
                                           folder, allowance, charge)
                if ran is not None:
                    outcome.mark("gitleaks")
                    for item in _json_in(_read(report) or "[]") or []:
                        relative = _relative_in(item.get("File"), folder)
                        line = int(item.get("StartLine") or 0)
                        if line in changed.get(relative, set()):
                            secret = str(item.get("Secret") or item.get("Match") or "")
                            hits.append(SecretHit(str(item.get("RuleID") or "gitleaks"), f"secret ({item.get('RuleID')})",
                                                  relative, line, mask(secret) if "REDACTED" not in secret else "********",
                                                  _fingerprint(f"{relative}:{item.get('Fingerprint') or line}"), "gitleaks"))
                    report.unlink(missing_ok=True)
            if trufflehog:
                ran = await self._run_tool(outcome, "secrets", "trufflehog",
                                           [trufflehog, "filesystem", str(folder), "--json", "--no-update",
                                            "--no-verification"], folder, allowance, charge)
                if ran is not None:
                    outcome.mark("trufflehog")
                    for line_text in ran[1].splitlines():
                        try:
                            item = json.loads(line_text)
                        except ValueError:
                            continue
                        data = ((item.get("SourceMetadata") or {}).get("Data") or {}).get("Filesystem") or {}
                        relative = _relative_in(data.get("file"), folder)
                        line = int(data.get("line") or 0)
                        if line in changed.get(relative, set()):
                            raw = str(item.get("Raw") or "")
                            hits.append(SecretHit(str(item.get("DetectorName") or "trufflehog").lower(),
                                                  f"{item.get('DetectorName') or 'secret'} credential", relative, line,
                                                  mask(raw), _fingerprint(raw), "trufflehog"))
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        return hits

    # ------------------------------------------------------------------ SAST
    async def _sast(self, outcome: SecurityOutcome, changes, current, allowance, charge) -> None:
        from engine.coding.verification.impact import is_test_file

        sources = {r: t for r, t in current.items() if not is_test_file(r) and not is_fixture_path(r)}
        if not sources:
            return
        builtin_new = 0
        for relative, text in sources.items():
            original = changes.get(relative)
            new, old = diff_issues(builtin_sast(relative, text), builtin_sast(relative, original) if original else [])
            outcome.sast += new
            outcome.sast_pre_existing += old
            builtin_new += len(new)
        outcome.mark("built-in rules", bool(builtin_new))
        python_files = [r for r in sources if Path(r).suffix.lower() in PY_SUFFIXES]
        bandit = self.tool("bandit") if python_files else None
        config = semgrep_config(self.root)
        semgrep = self.tool("semgrep") if config is not None else None
        if python_files and not bandit:
            outcome.note_missing("bandit")
        if config is not None and not semgrep:
            outcome.note_missing("semgrep")                      # the project has semgrep rules
        for name, executable, files, parse in (("bandit", bandit, python_files, parse_bandit),
                                               ("semgrep", semgrep, list(sources), parse_semgrep)):
            if not executable or not files:
                continue
            issues = await self._tool_issues(outcome, name, executable, {r: sources[r] for r in files}, parse, config,
                                             allowance, charge)
            if issues is None:
                continue
            originals = {r: changes[r] for r in files if changes.get(r)}
            before = []
            if issues and originals:
                before = await self._tool_issues(outcome, name, executable, originals, parse, config, allowance, charge) or []
            new, old = diff_issues(issues, before)
            outcome.sast += new
            outcome.sast_pre_existing += old
            outcome.mark(name, bool(new))

    async def _tool_issues(self, outcome, name, executable, files: dict[str, str], parse, config, allowance,
                           charge) -> list[SastIssue] | None:
        folder = self._write_copy(name, files)
        if name == "bandit":
            command = [executable, "-f", "json", "-q", *files]
        else:
            command = [executable, "--config", str(config), "--json", "--metrics=off", "--disable-version-check",
                       "--quiet", *files]
        try:
            ran = await self._run_tool(outcome, "sast", name, command, folder, allowance, charge)
            if ran is None:
                return None
            code, output = ran
            data = _json_in(output)
            if not isinstance(data, dict) or not isinstance(data.get("results"), list) or (
                    code not in (0, 1) and not data["results"]):   # no readable report: not run, never clean
                outcome.note_not_run(f"sast: {name}", f"unreadable output (exit code {code})", name)
                return None
            outcome.mark(name)
            issues = parse(output)
            for issue in issues:
                issue.file = _relative_in(issue.file, folder)
                if issue.file in files and issue.snippet.strip().lower() in ("", "requires login"):
                    # semgrep without a login prints "requires login" for every finding: identical keys would match a
                    # new issue to an old one, so the snippet is the line itself (review 2026-10-29)
                    lines = files[issue.file].split("\n")
                    issue.snippet = lines[issue.line - 1].strip()[:200] if 0 < issue.line <= len(lines) else ""
            return [i for i in issues if i.file in files]
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    # ------------------------------------------------------------------ dependencies
    def audit_tools(self, ecosystems: set[str]) -> list[tuple[str, list[str], Callable[[str], list | None], Path]]:
        """(name, command, parser, cwd) of the installed audit tools for the project's ecosystems."""
        tools = []
        root = self.root
        if PYPI in ecosystems:
            requirements = sorted(p.name for p in root.glob("requirements*.txt"))
            audit, safety = self.tool("pip-audit"), self.tool("safety")
            if audit:
                arguments = [a for r in requirements for a in ("-r", r)] or ["."]
                tools.append(("pip-audit", [audit, *arguments, "-f", "json", "--progress-spinner", "off"], parse_pip_audit, root))
            elif safety and requirements:
                tools.append(("safety", [safety, "check", "--json", *[a for r in requirements for a in ("-r", r)]],
                              parse_safety, root))
        if NPM in ecosystems and ((root / "node_modules").is_dir() or (root / "package-lock.json").is_file()):
            npm = self.tool("npm")             # as every other tool (the project's environment first)
            if npm:
                tools.append(("npm audit", [npm, "audit", "--json"], parse_npm_audit, root))
        if CARGO in ecosystems and (root / "Cargo.lock").is_file() and shutil.which("cargo") and self.tool("cargo-audit"):
            tools.append(("cargo audit", [shutil.which("cargo"), "audit", "--json"], parse_cargo_audit, root))
        if GO in ecosystems and self.tool("govulncheck"):
            tools.append(("govulncheck", [self.tool("govulncheck"), "-json", "./..."], parse_govulncheck, root))
        if NUGET in ecosystems and shutil.which("dotnet"):
            tools.append(("dotnet list package", [shutil.which("dotnet"), "list", "package", "--vulnerable",
                                                  "--include-transitive"], parse_dotnet, root))
        if GEM in ecosystems and (root / "Gemfile.lock").is_file():
            audit = self.tool("bundle-audit") or self.tool("bundler-audit")
            if audit:
                tools.append(("bundle-audit", [audit, "check", "--format", "json"], parse_bundle_audit, root))
        return tools

    async def _dependencies(self, outcome: SecurityOutcome, changes, allowance, charge) -> None:
        added = new_dependencies(changes, self.root)
        outcome.new_dependencies = sorted(f"{name} {version}".strip() for (_, name), version in added.items())
        ecosystems = {ecosystem for ecosystem, _ in project_dependencies(self.root)} | {e for e, _ in added}
        if not ecosystems:
            return
        tools = self.audit_tools(ecosystems)
        if not tools:
            outcome.note_not_run("dependency audit", "no audit tool installed for " + ", ".join(sorted(ecosystems))
                                 + " (pip-audit, npm audit, cargo audit, govulncheck, dotnet, bundle-audit)",
                                 "dependency audit")
            return
        new_names = {(e, n) for e, n in added}
        for name, command, parse, cwd in tools:
            ran = await self._run_tool(outcome, "dependency audit", name, command, cwd, allowance, charge)
            if ran is None:
                continue
            code, output = ran
            found = parse(output)
            if found is None:
                why = ("it needs the network and could not reach it" if NETWORK_FAILURE.search(output or "")
                       else f"unreadable output (exit code {code})")
                outcome.note_not_run(f"dependency audit: {name}", why, name)
                continue
            outcome.mark(name, bool(found))
            for vulnerability in found:
                vulnerability.new = (vulnerability.ecosystem, normalize_name(vulnerability.ecosystem, vulnerability.package)) in new_names
                vulnerability.blocking = vulnerability.new and vulnerability.severity in ("high", "critical")
                outcome.vulnerabilities.append(vulnerability)
        outcome.vulnerabilities.sort(key=lambda v: (not v.blocking, not v.new, v.package))

    # ------------------------------------------------------------------ licenses
    async def python_licenses(self, allowance, charge, outcome: SecurityOutcome | None = None) -> dict[str, dict]:
        """Installed distributions of the project's Python: {normalized name: {"version", "license"}}."""
        holder = outcome or SecurityOutcome()
        ran = await self._run_tool(holder, "licenses", "python metadata", [self.python, "-c", PYTHON_LICENSES_SCRIPT],
                                   self.root, allowance, charge)
        if ran is None or ran[0] != 0:
            return {}
        data = _json_in(ran[1].strip().splitlines()[-1] if ran[1].strip() else "")
        return {normalize_name(PYPI, k): v for k, v in (data or {}).items()} if isinstance(data, dict) else {}

    async def license_map(self, keys: Iterable[tuple[str, str]], allowance, charge,
                          outcome: SecurityOutcome | None = None,
                          versions: dict[tuple[str, str], str] | None = None) -> dict[tuple[str, str], tuple[str, str]]:
        """(ecosystem, name) -> (license expression, where it was read)."""
        keys = list(keys)
        result: dict[tuple[str, str], tuple[str, str]] = {}
        python = await self.python_licenses(allowance, charge, outcome) if any(e == PYPI for e, _ in keys) else {}
        lock = None
        if any(e == NPM for e, _ in keys):
            try:
                lock = json.loads((self.root / "package-lock.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                lock = None
        for ecosystem, name in keys:
            if ecosystem == PYPI and name in python:
                result[(ecosystem, name)] = (str(python[name].get("license") or ""), "installed metadata")
            elif ecosystem == NPM:
                result[(ecosystem, name)] = npm_license(self.root, name, lock)
            elif ecosystem == CARGO:
                result[(ecosystem, name)] = cargo_license(name, re.sub(r"^[=^~<> ]+", "", (versions or {}).get((ecosystem, name), "")))
            else:
                result[(ecosystem, name)] = ("", "")
        return result

    async def _licenses(self, outcome: SecurityOutcome, changes, allowance, charge) -> None:
        added = new_dependencies(changes, self.root)
        if not outcome.new_dependencies:
            outcome.new_dependencies = sorted(f"{name} {version}".strip() for (_, name), version in added.items())
        if not added:
            return
        licenses = await self.license_map(added, allowance, charge, outcome, added)
        for key, version in sorted(added.items()):
            expression, source = licenses.get(key, ("", ""))
            verdict = license_verdict(expression, self.license_allow) if expression else "unknown"
            outcome.licenses.append(LicenseRow(key[1], version, key[0], expression, verdict, source,
                                               blocking=self.license_blocking and verdict == "flagged"))
        outcome.mark("licenses", any(row.verdict != "allowed" for row in outcome.licenses))
