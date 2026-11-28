"""
Model-facing definitions of the security agent's tools (engine/domains/computing/security/tools.py): descriptions,
input schemas, the flat operation catalogues of the tools driven by an `action` argument
(engine/tools/framework/operations.py) and the MCP behaviour hints. Every statement here is checked against the tools'
code: change them together.
"""

from __future__ import annotations

from typing import Any

from engine.domains.computing.security import netscan, osvdb, readers
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec


def _flat(properties: dict[str, Any] | None = None, required: tuple[str, ...] = ()) -> dict[str, Any]:
    """The argument schema of one operation of a flat catalogue (its arguments are first-level properties)."""
    return {"type": "object", "properties": properties or {}, "required": list(required)}


# --------------------------------------------------------------------------- #
# sec_audit
# --------------------------------------------------------------------------- #

# defined with the tool in main_tools.py (the main-loop tool imports no other definition, I217 M2 g)
from engine.domains.computing.security.main_tools import (  # noqa: E402,F401
    AUDIT_ANNOTATIONS, AUDIT_DESCRIPTION, AUDIT_SCHEMA)


# --------------------------------------------------------------------------- #
# sec_read
# --------------------------------------------------------------------------- #

READ_DESCRIPTION = (
    "Reads one security file into findings: nmap XML, Lynis, ClamAV / rkhunter logs, SARIF, SBOM, osv-scanner, "
    "sshd_config, nftables, ufw rules.")
READ_SCHEMA = {"type": "object", "properties": {
    "path": {"type": "string", "description": "File"},
    "format": {"type": "string", "enum": list(readers.FORMATS), "description": "Omitted: detected"}},
    "required": ["path"]}
READ_ANNOTATIONS = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)


# --------------------------------------------------------------------------- #
# sec_vulns
# --------------------------------------------------------------------------- #

VULNS_DESCRIPTION = (
    "Known vulnerabilities matched OFFLINE against the OSV database (sec_vulndb): status, or scan of a project's "
    "lockfiles, an SBOM or this computer's packages. Ecosystems not downloaded are NOT checked.")
_VULNS_ARGS = {
    "target": {"type": "string", "default": "project",
               "description": "scan: what to check, project, sbom or system (any other value: project)"},
    "path": {"type": "string", "default": ".",
             "description": "scan of project / sbom: the project folder or the SBOM file"},
    "sarif": {"type": "boolean", "default": False, "description": "scan: also write a SARIF report to outputs/"}}
VULNS_SCHEMA = {"type": "object", "properties": {
    "action": {"type": "string", "enum": ["status", "scan"], "description": "Operation"},
    "target": {"type": "string", "description": "project, sbom or system"},
    "path": {"type": "string", "description": "Folder or SBOM"},
    "sarif": {"type": "boolean", "description": "SARIF report"}},
    "required": ["action"]}
VULNS_OPERATIONS = {
    "status": OperationSpec("The downloaded OSV ecosystems and their age"),
    "scan": OperationSpec("Match a project, an SBOM or this computer's packages against the offline database",
                          _flat(_VULNS_ARGS)),
}


# --------------------------------------------------------------------------- #
# sec_vulndb
# --------------------------------------------------------------------------- #

VULNDB_DESCRIPTION = (
    "Downloads the public OSV vulnerability database of the given ecosystems ONCE, after the user's OK, so sec_vulns "
    "matches offline. Only the ecosystem name is sent; replaces the older copy.")
VULNDB_SCHEMA = {"type": "object", "properties": {
    "ecosystems": {"type": "array", "minItems": 1, "items": {"type": "string", "enum": list(osvdb.DOWNLOADABLE)},
                   "description": "Ecosystems"}},
    "required": ["ecosystems"]}
VULNDB_ANNOTATIONS = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True,
                                     open_world_hint=True)


# --------------------------------------------------------------------------- #
# sec_malware
# --------------------------------------------------------------------------- #

MALWARE_DESCRIPTION = (
    "Malware: status (antivirus, signatures) or scan of path with Microsoft Defender (Windows) or ClamAV. Scans ask the "
    "user. Report only: nothing quarantined or deleted.")
_MALWARE_PATH = {"type": "string", "description": "scan: the file or folder to scan (folders recursively)"}
MALWARE_SCHEMA = {"type": "object", "properties": {
    "action": {"type": "string", "enum": ["status", "scan"], "description": "Operation"},
    "path": {"type": "string", "description": "File or folder"}},
    "required": ["action"]}
MALWARE_OPERATIONS = {
    "status": OperationSpec("Antivirus state and signature date"),
    "scan": OperationSpec("Scan a file or folder (report only)",
                          _flat({"path": _MALWARE_PATH}, ("path",))),
}
MALWARE_ANNOTATIONS = ToolAnnotations(read_only_hint=True)


# --------------------------------------------------------------------------- #
# sec_hardening
# --------------------------------------------------------------------------- #

HARDENING_DESCRIPTION = (
    "Hardening / rootkit checks run as the user, after the user's OK: lynis (Linux / macOS: hardening index, "
    "warnings, suggestions) or rkhunter (Linux). Returns the full check's sudo command. Changes nothing.")
HARDENING_SCHEMA = {"type": "object", "properties": {
    "action": {"type": "string", "enum": ["lynis", "rkhunter"], "description": "Program"}},
    "required": ["action"]}
HARDENING_OPERATIONS = {
    "lynis": OperationSpec("Lynis quick audit: hardening index, warnings, suggestions"),
    "rkhunter": OperationSpec("rkhunter rootkit checks (Linux)"),
}
HARDENING_ANNOTATIONS = ToolAnnotations(destructive_hint=False)


# --------------------------------------------------------------------------- #
# sec_netscan
# --------------------------------------------------------------------------- #

NETSCAN_DESCRIPTION = (
    "The user's HOME network only. networks: private networks, known devices (no packet sent). scan: nmap on ONE "
    "private address / range. Public addresses and host names are refused; each scan asks the user.")
_NETSCAN_ARGS = {
    "target": {"type": "string", "description": "scan: one private IP address or CIDR range, e.g. 192.168.1.0/24"},
    "profile": {"type": "string", "enum": list(netscan.PROFILES), "default": "devices",
                "description": "scan: devices = who is there; services = open services and their versions"},
    "top_ports": {"type": "integer", "description": "services profile: how many of the most common ports, clamped "
                                                    "to 1-1000; omitted: security_agent.top_ports (100)"}}
NETSCAN_SCHEMA = {"type": "object", "properties": {
    "action": {"type": "string", "enum": ["networks", "scan"], "description": "Operation"},
    "target": {"type": "string", "description": "Private IP or CIDR"},
    "profile": {"type": "string", "description": "devices (who is there) or services"},
    "top_ports": {"type": "integer", "description": "1-1000, clamped"}},
    "required": ["action"]}
NETSCAN_OPERATIONS = {
    "networks": OperationSpec("This computer's private networks and the devices it knows (no packet sent)"),
    "scan": OperationSpec("nmap scan of a private address or range (asks the user)",
                          _flat(_NETSCAN_ARGS, ("target",))),
}
NETSCAN_ANNOTATIONS = ToolAnnotations(destructive_hint=False, open_world_hint=True)


# --------------------------------------------------------------------------- #
# sec_password
# --------------------------------------------------------------------------- #

PASSWORD_DESCRIPTION = (
    "Was a password in known breaches? Have I Been Pwned k-anonymity: only 5 characters of its SHA-1 hash are sent. "
    "Never repeat it.")
PASSWORD_SCHEMA = {"type": "object", "properties": {
    "password": {"type": "string", "description": "Or sha1"},
    "sha1": {"type": "string", "pattern": "^\\s*([0-9A-Fa-f]{40})?\\s*$", "description": "SHA-1"}},
    "required": []}
PASSWORD_ANNOTATIONS = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=True)
