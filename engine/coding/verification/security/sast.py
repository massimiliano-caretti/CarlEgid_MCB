"""
SAST: built-in rules on the changed files, bandit / semgrep output parsing, local semgrep rules.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path

from engine.coding.verification.security.common import HIGH, LOW, MEDIUM, _clean_name, _json_in

# --------------------------------------------------------------------------- #
# SAST: built-in rules (classic issues, changed lines only)
# --------------------------------------------------------------------------- #

PY_SUFFIXES = {".py", ".pyw"}
JS_SUFFIXES = {".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".mts", ".cts", ".vue", ".svelte"}
GO_SUFFIXES = {".go"}


@dataclass(frozen=True)
class SastRule:
    id: str
    suffixes: frozenset
    pattern: re.Pattern
    severity: str
    clear_cut: bool                    # high + clear_cut = blocking
    message: str
    advice: str
    requires: str = ""                 # the file must also contain this text (e.g. child_process)


def _sast(rule_id: str, suffixes: set, pattern: str, severity: str, clear_cut: bool, message: str, advice: str,
          requires: str = "") -> SastRule:
    return SastRule(rule_id, frozenset(suffixes), re.compile(pattern), severity, clear_cut, message, advice, requires)


SQL = r"(?i:select\s|insert\s+into|update\s+\w+\s+set|delete\s+from|drop\s+table|create\s+table|alter\s+table)"


def _fstring(tail: str) -> str:
    """An f-string containing SQL followed by `tail` (inside the string), for both quote styles."""
    return "(?:" + "|".join(f"f{q}(?=[^{q}]*{SQL})[^{q}]*{tail}" for q in ('"', "'")) + ")"


def _quoted(after: str) -> str:
    """A plain string containing SQL followed by `after` (outside the string), for both quote styles."""
    return "(?:" + "|".join(f"{q}(?=[^{q}]*{SQL})[^{q}]*{q}{after}" for q in ('"', "'")) + ")"


# generic rule -> the specific rules that already report the same line
SUPERSEDED_BY = {"py-eval": ("py-eval-input",), "py-shell-true": ("py-shell-format",), "py-sql-fstring": ("py-sql-format",),
                 "py-yaml-load": ("py-yaml-unsafe",), "js-eval": ("js-eval-input",)}
SAST_RULES: tuple[SastRule, ...] = (
    # Python
    _sast("py-eval-input", PY_SUFFIXES, r"\b(?:eval|exec)\s*\(\s*(?:input\s*\(|request\.|flask\.request|sys\.argv|"
          r"os\.environ|self\.request|params\b|query\b)", HIGH, True,
          "eval/exec of user input", "Never evaluate input: parse it (json.loads, ast.literal_eval, int()...)."),
    _sast("py-eval", PY_SUFFIXES, r"(?<![\w.])(?:eval|exec)\s*\(\s*(?![\"'rbf]?[\"'])[A-Za-z_]", MEDIUM, False,
          "eval/exec of a non-literal value", "Avoid eval/exec; use ast.literal_eval or explicit parsing."),
    _sast("py-shell-format", PY_SUFFIXES, r"subprocess\.\w+\(\s*(?:f[\"']|[\"'][^\"']*[\"']\s*(?:%|\+|\.format)|"
          r"[^,)]*\.format\().*shell\s*=\s*True", HIGH, True,
          "shell=True with a command built from a formatted string (command injection)",
          "Pass a list of arguments without shell=True (or quote with shlex.quote)."),
    _sast("py-os-system-format", PY_SUFFIXES, r"\bos\.(?:system|popen)\(\s*(?:f[\"']|[\"'][^\"']*[\"']\s*(?:%|\+|\.format))",
          HIGH, True, "os.system/os.popen with a formatted command (command injection)",
          "Use subprocess.run with a list of arguments."),
    _sast("py-shell-true", PY_SUFFIXES, r"subprocess\.\w+\([^)]*shell\s*=\s*True", LOW, False,
          "subprocess call with shell=True", "Prefer a list of arguments without shell=True."),
    _sast("py-sql-format", PY_SUFFIXES, r"\.(?:execute|executemany|executescript|raw|text)\(\s*(?:" + _fstring(r"\{") +
          r"|" + _quoted(r"\s*(?:%\s*[\w(]|\+|\.format\()") + r")", HIGH, True,
          "SQL built with an f-string / concatenation passed to execute (SQL injection)",
          "Use query parameters: cursor.execute(\"... WHERE id = ?\", (value,))."),
    _sast("py-sql-fstring", PY_SUFFIXES, r"=\s*" + _fstring(r"\{"), MEDIUM, False,
          "SQL text built with an f-string", "Use query parameters instead of formatting values into SQL."),
    _sast("py-yaml-unsafe", PY_SUFFIXES, r"\byaml\.(?:load|load_all)\([^)]*Loader\s*=\s*(?:yaml\.)?(?:Loader|UnsafeLoader)\b|"
          r"\byaml\.unsafe_load\(", HIGH, True, "yaml loaded with an unsafe Loader (arbitrary object construction)",
          "Use yaml.safe_load."),
    _sast("py-yaml-load", PY_SUFFIXES, r"\byaml\.load\((?![^)]*Loader\s*=\s*(?:yaml\.)?C?(?:Safe|Base)Loader)", MEDIUM, False,
          "yaml.load without SafeLoader", "Use yaml.safe_load."),
    _sast("py-pickle", PY_SUFFIXES, r"\b(?:c?[Pp]ickle|dill|marshal|jsonpickle)\.loads?\(|\bshelve\.open\(", MEDIUM, False,
          "insecure deserialization (pickle-like load)", "Never unpickle untrusted data; use JSON."),
    _sast("py-tls-off", PY_SUFFIXES, r"\bverify\s*=\s*False\b|_create_unverified_context\(|check_hostname\s*=\s*False|"
          r"CERT_NONE\b", HIGH, False, "TLS certificate verification disabled",
          "Keep verification on (use a CA bundle for self-signed certificates)."),
    _sast("py-weak-password-hash", PY_SUFFIXES, r"(?i)(?:hashlib\.)?(?:md5|sha1)\((?=.*passw|.*pwd)", HIGH, True,
          "MD5/SHA1 used for a password", "Use a password hash: hashlib.scrypt, bcrypt, argon2."),
    _sast("py-mktemp", PY_SUFFIXES, r"\btempfile\.mktemp\(", MEDIUM, False, "tempfile.mktemp is race-prone",
          "Use tempfile.mkstemp / NamedTemporaryFile."),
    _sast("hardcoded-tmp", PY_SUFFIXES | JS_SUFFIXES | GO_SUFFIXES, r"[\"'`]/(?:var/)?tmp/[^\"'`]*[\"'`]", LOW, False,
          "hard-coded temporary path", "Use the platform temp directory API (tempfile, os.tmpdir())."),
    # JavaScript / TypeScript
    _sast("js-inner-html", JS_SUFFIXES, r"\.(?:innerHTML|outerHTML)\s*\+?=\s*(?![\"'][^\"'$]*[\"']\s*;?\s*$)(?:`[^`]*\$\{|"
          r"[^;\"'`]*[A-Za-z_$])", MEDIUM, False, "innerHTML set from a variable (XSS)",
          "Use textContent or build the elements (escape the values)."),
    _sast("js-insert-html", JS_SUFFIXES, r"\b(?:insertAdjacentHTML\s*\([^,]+,|document\.write(?:ln)?\s*\()\s*(?:`[^`]*\$\{|"
          r"[A-Za-z_$])", MEDIUM, False, "HTML inserted from a variable (XSS)", "Escape the value or use textContent."),
    _sast("js-eval-input", JS_SUFFIXES, r"(?<![\w.$])eval\s*\(\s*(?:req\.|request\.|location\.|document\.|window\.location|"
          r"params\b|query\b|input\b|event\.data)", HIGH, True, "eval of user input",
          "Never eval input: JSON.parse it or map it to known values."),
    _sast("js-eval", JS_SUFFIXES, r"(?<![\w.$])eval\s*\(\s*(?![\"'`][^\"'`]*[\"'`]\s*\))", MEDIUM, False,
          "eval of a non-literal value", "Avoid eval."),
    _sast("js-new-function", JS_SUFFIXES, r"\bnew\s+Function\s*\(", MEDIUM, False, "new Function (dynamic code)",
          "Avoid building code from strings."),
    _sast("js-exec-template", JS_SUFFIXES, r"(?<![\w$])(?:child_process\.|cp\.)?exec(?:Sync)?\s*\(\s*(?:`[^`]*\$\{|"
          r"[\"'][^\"']*[\"']\s*\+)", HIGH, True, "child_process exec with a command built from a template / concatenation "
          "(command injection)", "Use execFile/spawn with an argument array.", requires="child_process"),
    _sast("js-sql-template", JS_SUFFIXES, r"\.(?:query|execute|raw)\(\s*(?:`(?=[^`]*" + SQL + r")[^`]*\$\{|[\"'](?=[^\"']*" +
          SQL + r")[^\"']*[\"']\s*\+)", HIGH, True, "SQL built with a template string / concatenation (SQL injection)",
          "Use query placeholders (?, $1) with a values array."),
    _sast("js-tls-off", JS_SUFFIXES, r"rejectUnauthorized\s*:\s*false|NODE_TLS_REJECT_UNAUTHORIZED[\"']?\]?\s*=\s*[\"']?0",
          HIGH, False, "TLS certificate verification disabled", "Keep certificate verification on."),
    _sast("js-weak-password-hash", JS_SUFFIXES, r"(?i)createHash\(\s*[\"'](?:md5|sha1)[\"']\s*\)(?=.*passw|.*pwd)", HIGH, True,
          "MD5/SHA1 used for a password", "Use bcrypt / scrypt / argon2."),
    # Go
    _sast("go-tls-off", GO_SUFFIXES, r"InsecureSkipVerify\s*:\s*true", HIGH, False, "TLS certificate verification disabled",
          "Keep certificate verification on."),
)
COMMENT_LINE = re.compile(r"^\s*(?:#|//|\*|/\*)")


@dataclass
class SastIssue:
    tool: str                          # builtin | bandit | semgrep
    rule: str
    file: str
    line: int
    severity: str                      # high | medium | low
    message: str
    advice: str = ""
    snippet: str = ""
    blocking: bool = False

    def key(self) -> tuple[str, str, str, str]:
        """Identity independent of the position (code moves when lines are added above)."""
        return self.tool, self.rule, self.file, re.sub(r"\s+", " ", self.snippet).strip()

    def text(self) -> str:
        return f"{self.file}:{self.line}: [{self.tool} {self.rule}] {self.message}" + (f" - {self.advice}" if self.advice else "")

    def to_dict(self) -> dict:
        return asdict(self)


def builtin_sast(relative: str, text: str) -> list[SastIssue]:
    """Built-in rules on one file (all lines; the caller keeps the new ones)."""
    suffix = Path(relative).suffix.lower()
    rules = [rule for rule in SAST_RULES if suffix in rule.suffixes and (not rule.requires or rule.requires in text)]
    if not rules:
        return []
    issues: list[SastIssue] = []
    for number, line in enumerate(text.splitlines(), 1):
        if len(line) > 2000 or COMMENT_LINE.match(line) or "nosec" in line:
            continue
        found_ids: set[str] = set()
        for rule in rules:
            if not rule.pattern.search(line):
                continue
            if any(other in found_ids for other in SUPERSEDED_BY.get(rule.id, ())):
                continue                                   # the specific rule already reported this line
            found_ids.add(rule.id)
            issues.append(SastIssue("builtin", rule.id, relative, number, rule.severity, rule.message, rule.advice,
                                    line.strip()[:200], rule.severity == HIGH and rule.clear_cut))
    return issues


def diff_issues(current: list[SastIssue], original: list[SastIssue]) -> tuple[list[SastIssue], int]:
    left = Counter(issue.key() for issue in original)
    new, old = [], 0
    for issue in current:
        if left[issue.key()] > 0:
            left[issue.key()] -= 1
            old += 1
        else:
            new.append(issue)
    return new, old


BANDIT_SEVERITY = {"HIGH": HIGH, "MEDIUM": MEDIUM, "LOW": LOW}
SEMGREP_SEVERITY = {"ERROR": HIGH, "WARNING": MEDIUM, "INFO": LOW}


def parse_bandit(output: str) -> list[SastIssue]:
    data = _json_in(output)
    issues = []
    for item in (data or {}).get("results", []) if isinstance(data, dict) else []:
        severity = BANDIT_SEVERITY.get(str(item.get("issue_severity", "")).upper(), LOW)
        confident = str(item.get("issue_confidence", "")).upper() == "HIGH"
        code = str(item.get("code") or "")
        line = int(item.get("line_number") or 0)
        snippet = next((part.split(" ", 1)[1] if " " in part else "" for part in code.splitlines()
                        if part.split(" ", 1)[0] == str(line)), "")
        issues.append(SastIssue("bandit", str(item.get("test_id") or "B000"), _clean_name(item.get("filename")), line,
                                severity, str(item.get("issue_text") or ""), "", snippet.strip()[:200],
                                severity == HIGH and confident))
    return issues


def parse_semgrep(output: str) -> list[SastIssue]:
    data = _json_in(output)
    issues = []
    for item in (data or {}).get("results", []) if isinstance(data, dict) else []:
        extra = item.get("extra") or {}
        severity = SEMGREP_SEVERITY.get(str(extra.get("severity", "")).upper(), LOW)
        issues.append(SastIssue("semgrep", str(item.get("check_id") or "rule").rsplit(".", 1)[-1],
                                _clean_name(item.get("path")), int((item.get("start") or {}).get("line") or 0), severity,
                                str(extra.get("message") or "")[:300], "", str(extra.get("lines") or "").strip()[:200],
                                False))
    return issues


def semgrep_config(root: Path) -> Path | None:
    """Local semgrep rules of the project (never the registry: no network, no telemetry)."""
    for name in (".semgrep.yml", ".semgrep.yaml", "semgrep.yml", "semgrep.yaml", ".semgrep"):
        if (root / name).exists():
            return root / name
    return None
