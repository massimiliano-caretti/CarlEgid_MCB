"""
Vulnerable dependencies: the Vulnerability row and the parsers of the audit tools (pip-audit, safety,
npm audit, cargo audit, govulncheck, dotnet list package --vulnerable, bundle-audit).

cargo audit gives a CVSS vector, not a severity: the CVSS v3.0/v3.1 base score is computed locally with the standard
formula (FIRST specification, section 7) and mapped to the usual bands (>= 9 critical, >= 7 high, >= 4 medium, else
low). A v4 vector, a v2 vector or anything unparseable is "unknown" (never guessed "high").
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import asdict, dataclass

from engine.coding.verification.security.common import _json_in
from engine.coding.verification.security.dependencies import CARGO, GEM, GO, NPM, NUGET, PYPI


@dataclass
class Vulnerability:
    package: str
    version: str
    ecosystem: str
    id: str
    severity: str                      # critical | high | medium | low | unknown
    tool: str
    summary: str = ""
    fix: str = ""
    new: bool = False                  # the package was added / changed in the turn
    blocking: bool = False

    def text(self) -> str:
        fix = f", fixed in {self.fix}" if self.fix else ""
        return f"{self.package} {self.version} ({self.ecosystem}): {self.id} [{self.severity}]{fix} {self.summary}".strip()

    def to_dict(self) -> dict:
        return asdict(self)


def normalize_severity(value) -> str:
    text = str(value or "").strip().lower()
    if text in ("critical",):
        return "critical"
    if text in ("high", "important", "severe"):
        return "high"
    if text in ("moderate", "medium"):
        return "medium"
    if text in ("low", "info", "informational", "negligible"):
        return "low"
    try:
        score = float(text)
    except ValueError:
        return "unknown"
    return "critical" if score >= 9 else "high" if score >= 7 else "medium" if score >= 4 else "low"


# CVSS v3.x base metric weights (FIRST CVSS v3.1 specification, section 7.4; v3.0 uses the same values)
CVSS3_WEIGHTS = {
    "AV": {"N": 0.85, "A": 0.62, "L": 0.55, "P": 0.2},
    "AC": {"L": 0.77, "H": 0.44},
    "UI": {"N": 0.85, "R": 0.62},
    "C": {"H": 0.56, "L": 0.22, "N": 0.0}, "I": {"H": 0.56, "L": 0.22, "N": 0.0}, "A": {"H": 0.56, "L": 0.22, "N": 0.0},
}
CVSS3_PRIVILEGES = {"U": {"N": 0.85, "L": 0.62, "H": 0.27}, "C": {"N": 0.85, "L": 0.68, "H": 0.5}}   # by scope


def _cvss_roundup(value: float) -> float:
    """CVSS v3.1 Roundup: the smallest number with one decimal >= value (integer arithmetic, no float artefacts)."""
    whole = int(round(value * 100000))
    return whole / 100000.0 if whole % 10000 == 0 else (math.floor(whole / 10000) + 1) / 10.0


def cvss3_base_score(vector) -> float | None:
    """Base score of a "CVSS:3.0/..." or "CVSS:3.1/..." vector; None for v2 / v4 / malformed vectors."""
    parts = str(vector or "").strip().split("/")
    if not parts or parts[0] not in ("CVSS:3.0", "CVSS:3.1"):
        return None
    metrics: dict[str, str] = {}
    for part in parts[1:]:
        name, _, value = part.partition(":")
        if not value or name in metrics:
            return None
        metrics[name] = value
    try:
        scope = metrics["S"]
        if scope not in ("U", "C"):
            return None
        av, ac, ui = (CVSS3_WEIGHTS[n][metrics[n]] for n in ("AV", "AC", "UI"))
        pr = CVSS3_PRIVILEGES[scope][metrics["PR"]]
        c, i, a = (CVSS3_WEIGHTS[n][metrics[n]] for n in ("C", "I", "A"))
    except KeyError:
        return None
    iss = 1 - (1 - c) * (1 - i) * (1 - a)
    impact = 6.42 * iss if scope == "U" else 7.52 * (iss - 0.029) - 3.25 * (iss - 0.02) ** 15
    exploitability = 8.22 * av * ac * pr * ui
    if impact <= 0:
        return 0.0
    total = impact + exploitability if scope == "U" else 1.08 * (impact + exploitability)
    return _cvss_roundup(min(total, 10.0))


def cvss_severity(vector) -> str:
    """Severity of a CVSS vector: computed from the v3 base score; "unknown" for v4 / v2 / unparseable vectors."""
    score = cvss3_base_score(vector)
    return "unknown" if score is None else normalize_severity(str(score))      # 0.0 ("none") counts as low


NETWORK_FAILURE = re.compile(r"ENOTFOUND|EAI_AGAIN|ECONNREFUSED|ETIMEDOUT|getaddrinfo|Name or service not known|"
                             r"Temporary failure in name resolution|network is unreachable|Could not resolve|"
                             r"ConnectionError|Max retries exceeded|failed to fetch|couldn't fetch|unable to fetch|"
                             r"audit endpoint returned an error|No such host|offline", re.IGNORECASE)


def parse_pip_audit(output: str) -> list[Vulnerability] | None:
    data = _json_in(output)
    if data is None:
        return None
    items = data.get("dependencies", []) if isinstance(data, dict) else data if isinstance(data, list) else []
    found = []
    for item in items:
        for vuln in item.get("vulns") or []:
            found.append(Vulnerability(str(item.get("name")), str(item.get("version") or ""), PYPI, str(vuln.get("id")),
                                       normalize_severity(vuln.get("severity")), "pip-audit",
                                       str(vuln.get("description") or "")[:160], ", ".join(vuln.get("fix_versions") or [])))
    return found


def parse_safety(output: str) -> list[Vulnerability] | None:
    data = _json_in(output)
    if data is None:
        return None
    found = []
    if isinstance(data, dict):
        for vuln in data.get("vulnerabilities") or []:
            severity = vuln.get("severity")
            if isinstance(severity, dict):
                severity = severity.get("cvssv3", {}).get("base_severity") if isinstance(severity.get("cvssv3"), dict) else None
            found.append(Vulnerability(str(vuln.get("package_name")), str(vuln.get("analyzed_version") or ""), PYPI,
                                       str(vuln.get("vulnerability_id") or vuln.get("CVE") or "?"),
                                       normalize_severity(severity), "safety", str(vuln.get("advisory") or "")[:160],
                                       ", ".join(vuln.get("fixed_versions") or [])))
    elif isinstance(data, list):
        for row in data:
            if isinstance(row, list) and len(row) >= 5:
                found.append(Vulnerability(str(row[0]), str(row[2]), PYPI, str(row[4]), "unknown", "safety", str(row[3])[:160]))
    return found


def parse_npm_audit(output: str) -> list[Vulnerability] | None:
    data = _json_in(output)
    if not isinstance(data, dict) or "error" in data and "vulnerabilities" not in data and "advisories" not in data:
        return None
    found = []
    for name, item in (data.get("vulnerabilities") or {}).items():
        via = [v for v in item.get("via") or [] if isinstance(v, dict)]
        ids = ", ".join(str(v.get("url") or v.get("source") or "").rsplit("/", 1)[-1] for v in via[:3]) or "via dependency"
        fix = item.get("fixAvailable")
        found.append(Vulnerability(name, str(item.get("range") or ""), NPM, ids, normalize_severity(item.get("severity")),
                                   "npm audit", str(via[0].get("title") or "") if via else "",
                                   str(fix.get("version")) if isinstance(fix, dict) else ""))
    for advisory in (data.get("advisories") or {}).values():           # npm 6
        found.append(Vulnerability(str(advisory.get("module_name")), str(advisory.get("vulnerable_versions") or ""), NPM,
                                   str(advisory.get("id")), normalize_severity(advisory.get("severity")), "npm audit",
                                   str(advisory.get("title") or ""), str(advisory.get("patched_versions") or "")))
    return found


def parse_cargo_audit(output: str) -> list[Vulnerability] | None:
    data = _json_in(output)
    if not isinstance(data, dict):
        return None
    found = []
    for item in ((data.get("vulnerabilities") or {}).get("list") or []):
        advisory, package = item.get("advisory") or {}, item.get("package") or {}
        found.append(Vulnerability(str(package.get("name")), str(package.get("version") or ""), CARGO,
                                   str(advisory.get("id")), cvss_severity(advisory.get("cvss")),
                                   "cargo audit", str(advisory.get("title") or ""),
                                   ", ".join((item.get("versions") or {}).get("patched") or [])))
    return found


GO_LEVELS = ("low", "medium", "high")


def parse_govulncheck(output: str) -> list[Vulnerability] | None:
    decoder, found, osv, position, text = json.JSONDecoder(), {}, {}, 0, (output or "").strip()
    seen = False
    while position < len(text):
        try:
            item, end = decoder.raw_decode(text, position)
        except ValueError:
            break
        seen = True
        position = end
        while position < len(text) and text[position].isspace():
            position += 1
        if isinstance(item, dict) and "osv" in item:
            osv[item["osv"].get("id")] = item["osv"]
        if isinstance(item, dict) and "finding" in item:
            finding = item["finding"]
            trace = (finding.get("trace") or [{}])[0]
            key = (finding.get("osv"), trace.get("module"))
            # high only when the vulnerable symbol is called; a package imported / a module required: not reached
            # (review 2026-10-29)
            level = "high" if trace.get("function") else "medium" if trace.get("package") else "low"
            if key in found and GO_LEVELS.index(level) > GO_LEVELS.index(found[key].severity):
                found[key].severity = level
            elif key not in found:
                summary = (osv.get(finding.get("osv")) or {}).get("summary", "")
                found[key] = Vulnerability(str(trace.get("module") or "?"), str(trace.get("version") or ""), GO,
                                           str(finding.get("osv")), level, "govulncheck", str(summary)[:160],
                                           str(finding.get("fixed_version") or ""))
    return list(found.values()) if seen else None


# Top-level rows name a requested and a resolved version, transitive ones only the resolved one; a package with several
# advisories continues on lines holding only a severity and a URL (review 2026-10-29)
DOTNET_ROW = re.compile(r"^\s*>\s+(\S+)\s+(?:(\S+)\s+)?(\S+)\s+(Critical|High|Moderate|Medium|Low)\s+(\S+)",
                        re.IGNORECASE)
DOTNET_MORE = re.compile(r"^\s+(Critical|High|Moderate|Medium|Low)\s+(\S+)\s*$", re.IGNORECASE)


def parse_dotnet(output: str) -> list[Vulnerability] | None:
    if "error" in (output or "").lower() and ">" not in (output or ""):
        return None
    found: list[Vulnerability] = []
    last: tuple[str, str] | None = None
    for line in (output or "").splitlines():
        row, more = DOTNET_ROW.match(line), DOTNET_MORE.match(line)
        if row:
            last = (row.group(1), row.group(3))
            severity, url = row.group(4), row.group(5)
        elif more and last is not None:
            severity, url = more.group(1), more.group(2)
        else:
            last = None if line.strip() else last           # a heading ends the package's advisories
            continue
        found.append(Vulnerability(last[0], last[1], NUGET, url.rsplit("/", 1)[-1], normalize_severity(severity),
                                   "dotnet list package"))
    return found


def parse_bundle_audit(output: str) -> list[Vulnerability] | None:
    data = _json_in(output)
    if not isinstance(data, dict):
        return None
    found = []
    for item in data.get("results") or []:
        gem, advisory = item.get("gem") or {}, item.get("advisory") or {}
        found.append(Vulnerability(str(gem.get("name")), str(gem.get("version") or ""), GEM,
                                   str(advisory.get("id") or advisory.get("cve") or "?"),
                                   normalize_severity(advisory.get("criticality")), "bundle-audit",
                                   str(advisory.get("title") or ""), ", ".join(advisory.get("patched_versions") or [])))
    return found
