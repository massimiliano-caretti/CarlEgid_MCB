"""
Structured findings of a review, parsed and validated.

The reviewer answers with JSON:
  {"summary": "...", "findings": [{"severity": "high|medium|low", "category": "...", "message": "...",
                                   "evidence": "path/file.py:42" or "tests/test_x.py::test_y"}]}
Small models break JSON: the text is repaired with the helpers of tool_call_repair.py (trailing commas,
single quotes, Python literals, fenced blocks). Findings without evidence (file:line or a test id) and style
nitpicks are dropped; severities are normalised (critical -> high, minor -> low).

Maintainability (agent.review_maintainability, the owner's decision): a `maintainability` finding (duplicated logic,
dead code, naming inconsistent with the surrounding file, comment noise) is kept with severity LOW whatever the model
wrote, so it never blocks; the card shows it and the coordinator sends it to a fix round only when the project's
review guidelines ask for it (checks.maintainability_requested). With the setting off such findings are dropped like
the style ones (correctness-only review, as before). Formatting / naming / style stay dropped in both cases.
"""

from __future__ import annotations

import ast
import json
import re
from dataclasses import asdict, dataclass, field

from engine.agents.loop.tool_call_repair import INVALID_ARGUMENTS_KEY, parse_arguments

HIGH, MEDIUM, LOW = "high", "medium", "low"
CONFIRMED, UNVERIFIED = "confirmed", "unverified"
SEVERITIES = (HIGH, MEDIUM, LOW)
BLOCKING = {HIGH, MEDIUM}
SEVERITY_ALIASES = {
    "critical": HIGH, "blocker": HIGH, "major": HIGH, "error": HIGH, "severe": HIGH,
    "moderate": MEDIUM, "warning": MEDIUM, "med": MEDIUM,
    "minor": LOW, "info": LOW, "trivial": LOW, "note": LOW,
}
# Categories that are style, not correctness: never reported
STYLE_CATEGORIES = {"style", "nit", "nitpick", "naming", "formatting", "cosmetic", "typo"}
# Maintainability (low, never blocking) and the names models give it
MAINTAINABILITY = "maintainability"
MAINTAINABILITY_CATEGORIES = {MAINTAINABILITY, "maintainability_issue", "duplication", "duplicate", "duplicated_logic",
                              "dead_code", "dead-code", "readability", "comment_noise", "comments"}
FILE_LINE = re.compile(r"(?P<file>[\w./\\-]+\.[A-Za-z0-9]{1,6}):(?P<line>\d+)")
TEST_ID = re.compile(r"[\w./-]+::[\w\[\]./:-]+|\btest_\w+")
FENCED = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)
MAX_FINDINGS = 12


@dataclass
class Finding:
    severity: str
    message: str
    evidence: str
    category: str = "correctness"
    file: str = ""
    line: int | None = None
    snippet: str = ""                     # a few lines around file:line (shown by the card, opened in the code view)
    source: str = "reviewer"              # reviewer | verification
    key: str = ""                         # msg() template of the message (verification findings: translatable)
    params: dict = field(default_factory=dict)
    verification: str = ""                # confirmed | unverified | "" (not checked): finding_check.py
    verification_note: str = ""           # why (the deterministic check or the model's short reason)
    votes: dict = field(default_factory=dict)    # adversarial verification (adversarial.py): upheld, refuted, abstained
    failure_scenario: str = ""            # how the code fails, in the words of a verifier that upheld the finding

    @property
    def blocking(self) -> bool:
        """High/medium findings block, unless the re-check could not confirm them (never sent as fix requests)."""
        return self.severity in BLOCKING and self.verification != UNVERIFIED

    def to_dict(self) -> dict:
        return asdict(self)

    def as_line(self) -> str:
        return f"[{self.severity}] {self.message} ({self.evidence})"


def _loads(text: str):
    """JSON value from text, repaired when possible (None when not readable)."""
    text = text.strip()
    if not text:
        return None
    if text.startswith("{"):
        parsed = parse_arguments(text)
        return None if INVALID_ARGUMENTS_KEY in parsed else parsed
    for candidate in (text, re.sub(r",\s*([}\]])", r"\1", text)):
        try:
            return json.loads(candidate)
        except (json.JSONDecodeError, RecursionError):
            continue
    try:
        return ast.literal_eval(text)
    except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
        # The model's text, not code: an unhashable key ({[1]: 2}), a degenerate nesting... = not readable
        return None


def extract_json(text: str):
    """The JSON object (or list) the reviewer wrote: fenced block, whole text, or the outermost {...} / [...]."""
    candidates = [match.strip() for match in FENCED.findall(text or "")]
    stripped = (text or "").strip()
    candidates.append(stripped)
    for opener, closer in (("{", "}"), ("[", "]")):
        start, end = stripped.find(opener), stripped.rfind(closer)
        if 0 <= start < end:
            candidates.append(stripped[start:end + 1])
    for candidate in candidates:
        value = _loads(candidate)
        if isinstance(value, (dict, list)):
            return value
    return None


def normalize_severity(value) -> str | None:
    text = str(value or "").strip().lower()
    if text in SEVERITIES:
        return text
    return SEVERITY_ALIASES.get(text)


def finding_from(raw, source: str = "reviewer", severity_defaults: dict[str, str] | None = None,
                 maintainability: bool = True) -> Finding | None:
    """
    A validated finding, or None (not a dict, no message, no evidence, style only, unknown severity).
    severity_defaults: {check name: severity} of the project review checks (checks.py), used when a finding names
    its check and gives no severity. maintainability: keep `maintainability` findings (always low), else drop them.
    """
    if isinstance(raw, str):
        raw = {"message": raw}
    if not isinstance(raw, dict):
        return None
    message = str(raw.get("message") or raw.get("description") or raw.get("problem") or raw.get("title") or "").strip()
    category = str(raw.get("category") or raw.get("type") or "correctness").strip().lower() or "correctness"
    severity = normalize_severity(raw.get("severity") or raw.get("level") or raw.get("priority"))
    if severity is None and severity_defaults:
        severity = normalize_severity(severity_defaults.get(str(raw.get("check") or "").strip().lower()))
    if category in MAINTAINABILITY_CATEGORIES:
        if not maintainability:
            return None
        category, severity = MAINTAINABILITY, LOW              # never blocking, whatever the model wrote
    if not message or category in STYLE_CATEGORIES or severity is None:
        return None
    file = str(raw.get("file") or raw.get("path") or "").strip()
    line = raw.get("line")
    evidence = str(raw.get("evidence") or raw.get("location") or raw.get("test") or "").strip()
    if not evidence and file and str(line or "").isdigit():
        evidence = f"{file}:{line}"
    if file and str(line or "").isdigit() and not FILE_LINE.search(evidence):
        evidence = f"{file}:{line} {evidence}".strip()          # file / line given apart from prose evidence: kept
    match = FILE_LINE.search(evidence) or (FILE_LINE.search(message) if not evidence else None)
    if match:
        file = file or match["file"]
        line = line if str(line or "").isdigit() else match["line"]
        evidence = evidence or match.group(0)
    elif not (evidence and TEST_ID.search(evidence)):
        return None                                          # every finding must cite file:line or a test id
    return Finding(severity=severity, message=message[:600], evidence=evidence[:200], category=category[:40],
                   file=file[:300], line=int(line) if str(line or "").isdigit() else None, source=source)


@dataclass
class ParsedReview:
    findings: list[Finding]
    summary: str = ""
    readable: bool = True                 # False: no JSON could be read from the answer
    dropped: int = 0                      # findings discarded (no evidence, style, unknown severity)


def parse_review(text: str, source: str = "reviewer", severity_defaults: dict[str, str] | None = None,
                 maintainability: bool = True) -> ParsedReview:
    value = extract_json(text)
    if value is None:
        return ParsedReview([], readable=False)
    raw_items = value if isinstance(value, list) else (value.get("findings") or value.get("problems")
                                                       or value.get("issues") or [])
    if not isinstance(raw_items, list):
        raw_items = [raw_items]
    summary = str(value.get("summary") or value.get("verdict") or "") if isinstance(value, dict) else ""
    findings, dropped, seen = [], 0, set()
    for raw in raw_items:
        finding = finding_from(raw, source, severity_defaults, maintainability)
        if finding is None:
            dropped += 1
            continue
        key = (finding.evidence, finding.message[:80])
        if key in seen:
            continue
        seen.add(key)
        findings.append(finding)
    order = {HIGH: 0, MEDIUM: 1, LOW: 2}
    findings.sort(key=lambda f: order[f.severity])
    return ParsedReview(findings[:MAX_FINDINGS], summary[:500], True, dropped)


def attach_snippets(findings: list[Finding], root, context_lines: int = 4) -> None:
    """Adds the lines around file:line to each finding (for the card and the code view); missing files are skipped."""
    from pathlib import Path

    base = Path(root) if root else None
    for finding in findings:
        if not finding.file or not finding.line or base is None:
            continue
        path = Path(finding.file)
        path = path if path.is_absolute() else base / path
        try:
            resolved = path.resolve()
            if base.resolve() not in resolved.parents and resolved != base.resolve():
                continue                                     # only files of the project
            lines = resolved.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        start = max(0, finding.line - 1 - context_lines)
        end = min(len(lines), finding.line + context_lines)
        finding.snippet = "\n".join(f"{n + 1:>5}  {lines[n]}" for n in range(start, end))[:1500]
