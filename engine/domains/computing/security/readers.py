"""
The files of the security field read into findings (the format is recognised from the name and the content):

  nmap XML (-oX)                 hosts, open services, the risky ones
  Lynis report .dat / lynis.log  hardening index, warnings, suggestions
  ClamAV log                     detections and scan summary
  rkhunter log                   warnings, possible rootkits
  SARIF 2.1.0                    results of any scanner (code scanning, osv-scanner --format sarif...)
  CycloneDX / SPDX SBOM (JSON, SPDX tag-value)   the packages (then matched offline by sec_vulns)
  osv-scanner JSON               the vulnerabilities it found
  sshd_config                    the effective SSH server settings and their risks
  nftables .nft                  tables, chains, policies (an input chain that accepts by default)
  ufw rules (user.rules / user6.rules, `ufw status` text)   the allowed services
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from engine.domains.computing.security import audit, netscan, osvdb, scanners
from engine.domains.computing.security.probe import INFO, OK, RISK, WARNING, Finding

FORMATS = ("nmap_xml", "lynis_report", "lynis_log", "clamav_log", "rkhunter_log", "sarif", "sbom", "osv_scanner",
           "sshd_config", "nftables", "ufw_rules")


def detect(name: str, text: str) -> str:
    lowered = name.lower()
    head = (text or "")[:4000]
    if "<nmaprun" in head:
        return "nmap_xml"
    if lowered.endswith(".nft") or re.search(r"^\s*table\s+(inet|ip6?|arp|bridge|netdev)\s+\S+\s*\{", head, re.M):
        return "nftables"
    if "sshd_config" in lowered:
        return "sshd_config"
    if lowered.endswith((".rules",)) and ("### tuple ###" in text or "ufw-user-input" in text):
        return "ufw_rules"
    if re.search(r"^Status:\s*(active|inactive)", head, re.M) and "ufw" in lowered + head.lower():
        return "ufw_rules"
    if "lynis_version=" in head or "hardening_index=" in text or lowered.endswith("lynis-report.dat"):
        return "lynis_report"
    if "lynis" in lowered and lowered.endswith(".log"):
        return "lynis_log"
    if "rkhunter" in lowered or "Rootkit Hunter" in head:
        return "rkhunter_log"
    if "clam" in lowered or "SCAN SUMMARY" in text or re.search(r":\s+\S+\s+FOUND\s*$", text, re.M):
        return "clamav_log"
    if lowered.endswith(".spdx") or head.startswith("SPDXVersion:"):
        return "sbom"
    stripped = head.lstrip()
    if stripped.startswith("{"):
        try:
            data = json.loads(text)
        except ValueError:
            return ""
        if isinstance(data, dict):
            if "runs" in data and str(data.get("version", "")).startswith("2."):
                return "sarif"
            if data.get("bomFormat") == "CycloneDX" or "spdxVersion" in data:
                return "sbom"
            if isinstance(data.get("results"), list) and any("packages" in r for r in data["results"]
                                                             if isinstance(r, dict)):
                return "osv_scanner"
    return ""


def spdx_tag_value_packages(text: str) -> list[osvdb.Package]:
    found = []
    for block in re.split(r"^\s*PackageName:", text or "", flags=re.M)[1:]:
        purl = re.search(r"ExternalRef:\s*PACKAGE[-_]MANAGER\s+purl\s+(\S+)", block)
        version = re.search(r"^\s*PackageVersion:\s*(\S+)", block, re.M)
        parsed = osvdb.parse_purl(purl.group(1)) if purl else None
        if parsed:
            found.append(osvdb.Package(parsed[0], parsed[1], parsed[2] or (version.group(1) if version else ""),
                                       "SPDX SBOM"))
    return found


def parse_nftables(text: str) -> dict:
    tables = re.findall(r"^\s*table\s+(\w+)\s+(\S+)\s*\{", text or "", re.M)
    chains = []
    for match in re.finditer(r"chain\s+(\S+)\s*\{([^}]*)\}", text or "", re.S):
        body = match.group(2)
        hook = re.search(r"type\s+(\w+)\s+hook\s+(\w+)[^;]*;\s*(?:policy\s+(\w+))?", body)
        rules = [line.strip() for line in body.splitlines()
                 if line.strip() and not line.strip().startswith(("type ", "#", "policy"))]
        chains.append({"name": match.group(1), "hook": hook.group(2) if hook else "",
                       "policy": (hook.group(3) or "accept") if hook else "", "rules": len(rules),
                       "accepts": [r for r in rules if r.endswith("accept") and "dport" in r][:20]})
    return {"tables": [f"{family} {name}" for family, name in tables], "chains": chains}


def parse_ufw_rules(text: str) -> dict:
    """ufw user.rules ('### tuple ### allow tcp 22 0.0.0.0/0 any 0.0.0.0/0 in') or `ufw status` text."""
    rules = []
    for match in re.finditer(r"^### tuple ### (allow|deny|reject|limit) (\w+) (\S+) (\S+) (\S+) (\S+) (in|out)",
                             text or "", re.M):
        action, proto, dport, dst, sport, src, direction = match.groups()
        rules.append({"action": action, "proto": proto, "port": dport, "from": src, "direction": direction})
    if not rules:
        status = audit.parse_ufw_status(text)
        for line in status.get("rules", []):
            parts = re.split(r"\s{2,}", line.strip())
            if len(parts) >= 3:
                rules.append({"action": parts[1].split()[0].lower(), "proto": "", "port": parts[0],
                              "from": parts[2], "direction": "in" if "IN" in parts[1] else ""})
        return {"active": status.get("active"), "rules": rules}
    return {"active": None, "rules": rules}


def read_security_file(path: Path, text: str, wanted: str = "") -> tuple[str, list[Finding], dict]:
    """(format, findings, data) of one file; ValueError when the format is not one of the field."""
    kind = wanted or detect(path.name, text)
    source = path.name
    if kind == "nmap_xml":
        scan = netscan.parse_nmap_xml(text)
        notes = netscan.host_findings(scan)
        findings = [Finding("network", f"{scan['summary']['up']} devices up, "
                                       f"{sum(len(h['ports']) for h in scan['hosts'])} open ports", INFO,
                            scan.get("args", ""), source)]
        findings += [Finding("network", f"{n['address']} port {n['port']} ({n['service']}): {n['why']}", WARNING,
                             f"{n['hostname'] or n['vendor']} {n['product']}".strip(), source,
                             risk=n["why"], fix="turn the service off on that device or protect it with a strong "
                                                "password / its firewall; never forward it on the router",
                             verify="scan that device again") for n in notes]
        return kind, findings, scan
    if kind in ("lynis_report", "lynis_log"):
        data = scanners.parse_lynis_report(text) if kind == "lynis_report" else scanners.parse_lynis_log(text)
        findings = [Finding("hardening", f"Lynis hardening index {data['hardening_index']}", INFO, "", source)]
        findings += [Finding("hardening", f"[{w['id']}] {w['text']}", WARNING, w.get("details", ""), source,
                             fix=w.get("solution", "")) for w in data["warnings"]]
        findings += [Finding("hardening", f"[{s['id']}] {s['text']}", INFO, s.get("details", ""), source,
                             fix=s.get("solution", "")) for s in data["suggestions"][:60]]
        return kind, findings, data
    if kind == "clamav_log":
        data = scanners.parse_clamscan(text)
        findings = [Finding("malware", f"Detected: {d['signature']}", RISK, d["path"], source,
                            risk="a file matches a malware signature",
                            fix="do not open it; check it (a false positive is possible), then move it to quarantine "
                                "or CarlEgid's trash with your OK", verify="scan the folder again")
                    for d in data["detections"]]
        if not findings:
            findings.append(Finding("malware", "No detections in the log", OK, json.dumps(data["summary"]), source))
        return kind, findings, data
    if kind == "rkhunter_log":
        data = scanners.parse_rkhunter(text)
        findings = [Finding("hardening", w[:200], WARNING, "", source,
                            fix="check the item (many rkhunter warnings are false positives after updates: "
                                "sudo rkhunter --propupd once the system is known clean)") for w in data["warnings"]]
        if data.get("possible_rootkits"):
            findings.insert(0, Finding("hardening", f"rkhunter: {data['possible_rootkits']} possible rootkits", RISK,
                                       "", source, risk="a rootkit hides an attacker's control of the computer",
                                       fix="disconnect from the network and check from a live USB system"))
        return kind, findings or [Finding("hardening", "rkhunter: no warnings", OK, "", source)], data
    if kind == "sarif":
        rows = osvdb.read_sarif(json.loads(text))
        level = {"error": RISK, "warning": WARNING, "note": INFO}
        findings = [Finding("sarif", f"[{r['rule']}] {r['message']}"[:220], level.get(r["level"], WARNING),
                            r["location"], f"{source} ({r['tool']})", fix=sarif_fix(r)) for r in rows]
        return kind, findings, {"results": rows}
    if kind == "sbom":
        if text.lstrip().startswith("{"):
            packages, label = osvdb.sbom_packages(json.loads(text))
        else:
            packages, label = spdx_tag_value_packages(text), "SPDX tag-value"
        return kind, [Finding("vulnerabilities", f"{label}: {len(packages)} packages with a version", INFO,
                              ", ".join(f"{p.name}@{p.version}" for p in packages[:20]), source,
                              fix="match them offline: sec_vulns action scan with this file")], {
            "format": label, "packages": [p.__dict__ for p in packages[:2000]]}
    if kind == "osv_scanner":
        matches = osvdb.parse_osv_scanner(json.loads(text))
        return kind, vulnerability_findings(matches, source), {"matches": [m.to_dict() for m in matches[:500]]}
    if kind == "sshd_config":
        settings = audit.parse_sshd_config(text)
        return kind, audit.sshd_findings(settings, source, None), {"settings": settings}
    if kind == "nftables":
        data = parse_nftables(text)
        findings = []
        for chain in data["chains"]:
            if chain["hook"] == "input":
                open_policy = chain["policy"] == "accept"
                findings.append(Finding("firewall", f"nftables input chain '{chain['name']}': policy {chain['policy']},"
                                                    f" {chain['rules']} rules", WARNING if open_policy else OK,
                                        "; ".join(chain["accepts"]), source,
                                        risk="what no rule blocks is accepted" if open_policy else "",
                                        fix="policy drop; with explicit accept rules for the services you use"
                                        if open_policy else ""))
        return kind, findings or [Finding("firewall", "No input chain in this ruleset", INFO,
                                          ", ".join(data["tables"]), source)], data
    if kind == "ufw_rules":
        data = parse_ufw_rules(text)
        findings = [Finding("firewall", f"ufw {r['action']} {r['port']}/{r['proto'] or 'any'} from {r['from']}",
                            WARNING if r["action"] == "allow" and r["from"] in ("0.0.0.0/0", "::/0", "Anywhere",
                                                                                "Anywhere (v6)") else INFO,
                            "", source) for r in data["rules"]]
        return kind, findings or [Finding("firewall", "No ufw rules", INFO, "", source)], data
    raise ValueError(f"{path.name}: not a file of the security field (nmap XML, Lynis report, ClamAV / rkhunter log, "
                     "SARIF, CycloneDX / SPDX SBOM, osv-scanner JSON, sshd_config, nftables .nft, ufw rules)")


def sarif_fix(row: dict) -> str:
    """The canonical fix of one SARIF result (engine/coding/assist/security_fixes.py: by rule id, then keywords of the
    rule and message, language from the file); a dependency scanner's result gets the dependency fix. "" if unknown."""
    from engine.coding.assist.security_fixes import remedy_text

    file = re.sub(r":\d+$", "", str(row.get("location") or ""))
    dependency = "osv" in str(row.get("tool") or "").lower()
    return remedy_text("" if dependency else str(row.get("rule") or ""), "vulnerable_dependency" if dependency else "",
                       "" if dependency else str(row.get("message") or ""), file)


def vulnerability_findings(matches: list[osvdb.Match], source: str) -> list[Finding]:
    level = {"critical": RISK, "high": RISK, "medium": WARNING, "low": INFO}
    findings = []
    for item in matches:
        fix = (f"update {item.package.name} to {item.fixed[0]} or later" if item.fixed
               else "no fixed version yet: remove or replace the package, or limit its exposure")
        findings.append(Finding(
            "vulnerabilities", f"{item.package.name} {item.package.version}: {item.id}"
                               + (f" ({item.severity})" if item.severity else ""),
            level.get(item.severity, WARNING), item.summary, item.package.source or source,
            risk=", ".join(item.aliases[:3]), fix=fix,
            verify="scan again: the package version is no longer affected",
            extra={"ecosystem": item.package.ecosystem, "url": f"https://osv.dev/vulnerability/{item.id}"}))
    return findings
