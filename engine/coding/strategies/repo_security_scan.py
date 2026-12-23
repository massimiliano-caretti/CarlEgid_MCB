"""
Security scan of a whole project (review_changes target "repo", kind "security"): the scanners of the coding turns'
security gate (engine/coding/verification/security: secrets, SAST, dependency audit, licenses) run on every file of
the project instead of a turn's changed files, then the findings are triaged for a person or a model to act on.

  files     the project's tracked files (`git ls-files`, the neutralised git of review_on_demand.py), else a walk that
            skips the gate's SKIPPED_DIRS; binaries and files over the gate's size limit left out; manifests first
            (the dependency audit and the licenses read them), then code, then the rest; at most MAX_FILES.
  scanners  one SecurityGate over batches of the gate's own batch size; the first batch at the thorough level (the
            dependency audit and the licenses run once), the others at the standard level; one shared time budget.
  triage    the same problem twice is one finding (same file, line and message); ranked like the review panel
            (high > medium > low); at most MAX_PER_RULE findings of one rule and MAX_FINDINGS in all, the rest
            counted in `triage`.
  fix       every finding carries its canonical fix ("remedy", security_fixes.py) or a generic one, and the chat
            message that asks for it ("fix_prompt"). Nothing is ever changed here: the model fixes with its edit tools.

The result has the shape of review_panel.review_panel's, so the same card shows it (interface/js/components/
review_dialog.js). Never raises for a broken scanner: what did not run is listed in security.not_run.
"""

from __future__ import annotations

import logging
import shutil
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from engine.core.service_views import SettingsView
from engine.core import foreign_dirs

logger = logging.getLogger(__name__)

REPO, REPO_LABEL = "repo", "whole project"
MAX_FILES = 600
MAX_FINDINGS = 40
MAX_PER_RULE = 5
SCAN_BUDGET_S = 300.0
CODE_SUFFIXES = {".py", ".pyw", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".mts", ".cts", ".vue", ".svelte", ".go",
                 ".rb", ".php", ".java", ".kt", ".cs", ".rs", ".c", ".cc", ".cpp", ".h", ".hpp", ".sh", ".bash"}
BINARY_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".pdf", ".zip", ".gz", ".tgz", ".xz", ".7z",
                   ".tar", ".whl", ".so", ".dll", ".dylib", ".exe", ".bin", ".pyc", ".class", ".jar", ".woff",
                   ".woff2", ".ttf", ".otf", ".mp3", ".mp4", ".wav", ".ogg", ".mov", ".sqlite", ".db", ".npz", ".npy",
                   ".pt", ".onnx", ".gguf", ".safetensors"}
GENERIC_FIX = "Remove the unsafe pattern at that line with the smallest change; keep the behaviour and add a test."


@dataclass
class RepoTarget:
    """What fix_prompt and the card read of a target (review_targets.ReviewTarget's fields)."""
    root: Path
    kind: str = REPO
    label: str = REPO_LABEL
    on_disk: bool = True


# --------------------------------------------------------------------------- #
# The files of the project
# --------------------------------------------------------------------------- #

def _tracked(root: Path) -> list[str] | None:
    """`git ls-files` of the project (None when it is not a repository or git fails)."""
    from engine.coding.strategies.review_on_demand import ReviewOnDemandError, _git

    if not (root / ".git").exists():
        return None
    try:
        return foreign_dirs.outside_foreign(root, [line for line in _git(root, "ls-files", "-z").split("\x00")
                                                   if line.strip()])           # never a foreign folder's files
    except ReviewOnDemandError:
        return None


def _walked(root: Path, skipped: set[str]) -> list[str]:
    found: list[str] = []
    for folder, folders, files in foreign_dirs.walk(root):
        folders[:] = sorted(name for name in folders if name not in skipped and not name.startswith("."))
        found += [str((Path(folder) / name).relative_to(root)) for name in sorted(files)]
        if len(found) > MAX_FILES * 4:
            break
    return found


def repo_files(root: Path) -> tuple[list[str], int]:
    """(the files to scan, how many scannable files the project has): manifests, then code, then the rest."""
    from engine.coding.verification.security.common import MAX_FILE_BYTES, SKIPPED_DIRS
    from engine.coding.verification.security.dependencies import is_manifest

    candidates = _tracked(root)
    if candidates is None:
        candidates = _walked(root, SKIPPED_DIRS)
    scannable = []
    for relative in candidates:
        path = Path(relative)
        if set(path.parts[:-1]) & SKIPPED_DIRS or path.suffix.lower() in BINARY_SUFFIXES:
            continue
        try:
            full = root / relative
            if full.is_symlink() or not full.is_file() or full.stat().st_size > MAX_FILE_BYTES:
                continue
        except OSError:
            continue
        scannable.append(relative)
    order = {True: 0, False: 1}
    scannable.sort(key=lambda r: (order[is_manifest(r)], order[Path(r).suffix.lower() in CODE_SUFFIXES], r))
    return scannable[:MAX_FILES], len(scannable)


# --------------------------------------------------------------------------- #
# Triage: dedupe, rank, cap, a fix for every finding
# --------------------------------------------------------------------------- #

def _rule_of(row: dict) -> str:
    message = row.get("message") or ""
    return message.split("]", 1)[0] + "]" if message.startswith("[") else message.split(":", 1)[0]


def triage(rows: list[dict]) -> tuple[list[dict], dict]:
    """(the findings kept, {"found", "duplicates", "capped"}): exact duplicates merged, ranked, capped per rule."""
    from engine.coding.strategies.review_panel import rank

    unique, seen = [], set()
    for row in rows:
        key = (row.get("file"), row.get("line"), row.get("message"))
        if key not in seen:
            seen.add(key)
            unique.append(row)
    ranked = rank(unique)
    kept, per_rule = [], {}
    for row in ranked:
        rule = _rule_of(row)
        per_rule[rule] = per_rule.get(rule, 0) + 1
        if per_rule[rule] <= MAX_PER_RULE and len(kept) < MAX_FINDINGS:
            row["remedy"] = row.get("remedy") or GENERIC_FIX
            kept.append(row)
    return kept, {"found": len(rows), "duplicates": len(rows) - len(unique), "capped": len(ranked) - len(kept)}


# --------------------------------------------------------------------------- #
# The scan
# --------------------------------------------------------------------------- #

def default_gate(services: SettingsView, root: Path, work_dir: Path, level: str):
    """The security gate of the coding turns, with the settings' license options."""
    from engine.coding.verification.loop_hooks import security_options
    from engine.coding.verification.security.gate import SecurityGate

    options = security_options(services.settings.agent)
    return SecurityGate(root, level=level, python=str(services.settings.agent.python_executable), work_dir=work_dir,
                        license_allow=options.get("license_allow") or None,
                        license_blocking=bool(options.get("license_blocking")))


async def scan_repo(services: SettingsView, root: Path, *, gate_factory: Callable | None = None,
                    budget_s: float = SCAN_BUDGET_S) -> dict:
    """The triaged security findings of the whole project, in the review panel's result shape."""
    from engine.coding.strategies.review_panel import fix_prompt, gate_rows
    from engine.coding.verification.security.common import MAX_FILES as GATE_BATCH, STANDARD, THOROUGH

    started = time.monotonic()
    root = Path(root).resolve()
    target = RepoTarget(root)
    files, total = repo_files(root)
    result = {"target": {"kind": REPO, "label": REPO_LABEL, "ref": "", "base": "", "on_disk": True, "note": ""},
              "reviewers": [], "findings": [], "dismissed": [], "diagnostics": [], "root": str(root), "model": "",
              "error": "", "parallel": 0, "ran": bool(files)}
    checked, not_run, rows = [], [], []
    if total > len(files):
        not_run.append({"what": f"{total - len(files)} files", "why": f"only the first {len(files)} are scanned"})
    if not files:
        return {**result, "summary": "No files to scan in the project", "security": {"checked": [], "not_run": []},
                "seconds": 0.0, "triage": {"found": 0, "duplicates": 0, "capped": 0}, "files": 0}
    make_gate = gate_factory or default_gate
    work_dir = Path(tempfile.mkdtemp(prefix="carlegid-repo-security-"))
    deadline = time.monotonic() + budget_s
    try:
        for start in range(0, len(files), GATE_BATCH):
            if time.monotonic() >= deadline:
                not_run.append({"what": f"{len(files) - start} files", "why": "no time left in the scan budget"})
                break
            batch = {relative: None for relative in files[start:start + GATE_BATCH]}     # None: all of it is new
            try:
                gate = make_gate(services, root, work_dir, THOROUGH if start == 0 else STANDARD)
                outcome = await gate.check(batch, allowance=lambda: max(0.0, deadline - time.monotonic()))
            except Exception as exc:                          # a broken scanner never breaks the scan
                logger.warning("Security scan of %s: batch %d failed: %s", root, start, exc)
                not_run.append({"what": "security tools", "why": f"{type(exc).__name__}: {exc}"[:200]})
                continue
            rows += gate_rows(outcome, root, root, limit=10_000)
            checked += [name for name in outcome.checked if name not in checked]
            not_run += [item for item in outcome.not_run if item not in not_run]
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
    findings, counts = triage(rows)
    for row in findings:
        row["fix_prompt"] = fix_prompt(row, target)
    diagnostics = [{"file": row["file"], "line": row["line"] or 1, "message": row["message"],
                    "severity": row["severity"], "source": "CarlEgid security scan"} for row in findings if row["file"]]
    summary = f"{len(files)} files scanned, {counts['found']} problems found, {len(findings)} shown"
    return {**result, "findings": findings, "diagnostics": diagnostics, "summary": summary,
            "security": {"checked": checked, "not_run": not_run}, "triage": counts, "files": len(files),
            "seconds": round(time.monotonic() - started, 1)}
