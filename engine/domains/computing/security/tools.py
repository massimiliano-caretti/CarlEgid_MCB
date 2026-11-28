"""
Tools of the security agent (declared in engine/domains/computing/security/agent.py).

Main loop (keyword-only, read-only, no network): sec_audit.
Agent only:
  sec_read      reads a file of the field (nmap XML, Lynis report, ClamAV / rkhunter log, SARIF, SBOM, osv-scanner
                JSON, sshd_config, nftables, ufw rules) into findings
  sec_vulns     known vulnerabilities of a project, an SBOM or this computer's packages, matched OFFLINE against the
                downloaded OSV database (osv-scanner when installed, else the built-in matcher); SARIF export
  sec_vulndb    downloads the OSV database of some ecosystems ONCE, after the user's OK (online service "osv")
  sec_malware   malware scan of a file / folder on request (Microsoft Defender on Windows, ClamAV elsewhere): nothing
                is quarantined or removed; antivirus status
  sec_hardening Lynis / rkhunter hardening and rootkit checks (reports into the chat's outputs folder)
  sec_netscan   the networks of this computer and the devices it knows (no packet sent); a scan of the HOME network
                with nmap (private ranges only, fixed profiles)
  sec_password  Have I Been Pwned k-anonymity check (online service "hibp": only 5 characters of the hash leave)

Rules kept by the tools themselves: every result comes from a program or a parser (never from the model); every
scan and every program run is confirmed by the user (always_confirm: the dialog even with full access); a public
address is refused before anything runs; nothing changes the system (fixes are proposed with their command and
applied only by the sysadmin agent's confirmed fix tool, or by the user); outputs never overwrite a file; the password
and its hash never reach a log, a result or the network.
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

import httpx

from engine.domains.framework import dependencies, online
from engine.coding.workspace.paths import resolve_code_path
from engine.domains.computing.security import audit, main_tools, netscan, osvdb, pwned, readers, scanners
from engine.domains.computing.security import tool_schemas as defs
from engine.domains.computing.security.main_tools import (  # noqa: F401  (re-exported: every old name stays here)
    GROUP, MAX_FINDINGS, SecAuditTool, _SecTool, _agent, _findings_payload, _finish, _require, settings_of)
from engine.domains.computing.security.probe import OK, RISK, Finding, Probe, sort_findings, summary  # noqa: F401
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool, finish, to_json  # noqa: F401
from engine.domains.framework.lazy_exports import lazy_exports
from engine.tools.files.files import is_sensitive_path
from engine.tools.media.subtitles import unique_output
from engine.core.service_views import SettingsView

TRANSPORT: httpx.AsyncBaseTransport | None = None      # tests replace it (no real network in tests)
USER_AGENT = "CarlEgid-security-agent"
# The main-loop tool sec_audit, the base class and the shared helpers live in main_tools.py (I217 M2 g: the tool the
# main loop creates at startup imports that module only); PROBE_FACTORY is read from there at every access, so a test
# replaces it on main_tools (one place for every security tool).
__getattr__, __dir__ = lazy_exports(__name__, {"engine.domains.computing.security.main_tools": ("PROBE_FACTORY",)})


def _user_file(raw: Any, context: ToolContext) -> Path:
    path = resolve_code_path(str(raw or ""), context)
    if is_sensitive_path(str(path), context):
        raise ValueError(f"{path.name} is a protected file")
    if not path.exists():
        raise FileNotFoundError(f"not found: {path}")
    return path


def _output(context: ToolContext, stem: str, suffix: str) -> Path:
    return unique_output(context.workspace / "outputs", stem, suffix)


# --------------------------------------------------------------------------- #
# Files of the field
# --------------------------------------------------------------------------- #

class SecReadTool(_SecTool):
    name = "sec_read"
    read_only = True
    reads_external_files = True
    path_scope = PATH_SCOPE_READ
    description = defs.READ_DESCRIPTION
    input_schema = defs.READ_SCHEMA
    annotations = defs.READ_ANNOTATIONS

    async def act(self, action, a, context):
        path = _user_file(a.get("path"), context)
        if not path.is_file():
            raise ValueError(f"{path} is a folder: give one file")
        text = path.read_bytes()[:20_000_000].decode("utf-8", errors="replace")
        kind, findings, data = readers.read_security_file(path, text, str(a.get("format") or ""))
        payload = _findings_payload(findings, file=path.name, format=kind)
        if kind == "sbom":
            payload["packages"] = len(data.get("packages", []))
        return _finish(context, payload)


# --------------------------------------------------------------------------- #
# Known vulnerabilities (offline)
# --------------------------------------------------------------------------- #

def _system_packages(probe: Probe) -> tuple[list[osvdb.Package], list[str]]:
    """Installed packages of this computer that OSV covers, and notes on what could not be listed."""
    notes = []
    packages = osvdb.engine_python_packages()
    if probe.os_name == "linux":
        release = osvdb.os_release(probe.read("/etc/os-release") or "")
        out = probe.run(["dpkg-query", "-W", "-f", "${source:Package}\t${Version}\t${db:Status-Abbrev}\n"], 60)
        if out.ok:
            listed = osvdb.dpkg_packages(out.out, release)
            packages += listed
            if not listed:
                notes.append(f"distribution {release.get('ID', '?')} is not covered by the offline matcher "
                             "(Debian / Ubuntu are)")
        else:
            notes.append("dpkg not found: only CarlEgid's own Python packages were checked (rpm-based "
                         "distributions: use osv-scanner or the distribution's own advisories)")
    else:
        notes.append("Windows / macOS system software is not in OSV: only CarlEgid's own Python packages were "
                     "checked; keep the system updated through its own update service")
    return packages, notes


class SecVulnsTool(_SecTool):
    name = "sec_vulns"
    description = defs.VULNS_DESCRIPTION
    input_schema = defs.VULNS_SCHEMA
    operations, operation_key = defs.VULNS_OPERATIONS, "action"
    path_scope = PATH_SCOPE_READ
    reads_external_files = True

    async def act(self, action, a, context):
        services: SettingsView = context.services
        root = osvdb.db_dir(services.settings)
        if action == "status":
            rows = osvdb.status(root)
            limit = settings_of(context.services).osv_max_age_days
            return _finish(context, {"database": str(root), "ecosystems": rows,
                                     "old": [r["ecosystem"] for r in rows if r["age_days"] > limit],
                                     "hint": "" if rows else "No database yet: sec_vulndb download (asks the user's "
                                                             "OK, once)"})
        if action != "scan":
            raise ValueError("action must be status or scan")
        target = str(a.get("target") or "project")
        packages, notes, program = [], [], "built-in OSV matcher"
        if target == "system":
            packages, notes = await asyncio.to_thread(_system_packages, main_tools.PROBE_FACTORY())
            source = "this computer"
        else:
            path = _user_file(a.get("path") or ".", context)
            source = path.name
            if target == "sbom":
                text = path.read_text(encoding="utf-8", errors="replace")
                if text.lstrip().startswith("{"):
                    packages, _ = osvdb.sbom_packages(json.loads(text))
                else:
                    packages = readers.spdx_tag_value_packages(text)
            else:
                scanned = await self._osv_scanner(path, root, context)
                if scanned is not None:
                    matches, program = scanned
                    return self._report(context, matches, [], program, source, a, [])
                packages = osvdb.project_packages(path if path.is_dir() else path.parent)
        if not packages:
            return _finish(context, {"source": source, "packages": 0, "notes": notes + [
                "no package with an exact version found (a lockfile gives exact versions)"]})
        matches, missing = await asyncio.to_thread(osvdb.match, packages, root)
        return self._report(context, matches, missing, program, source, a, notes, len(packages))

    async def _osv_scanner(self, path: Path, root: Path, context) -> tuple[list[osvdb.Match], str] | None:
        """osv-scanner on the project with the offline database (None when not installed / not usable)."""
        program = dependencies._program("osv-scanner")
        if not program or not osvdb.status(root):
            return None
        probe = main_tools.PROBE_FACTORY()
        env = {"OSV_SCANNER_LOCAL_DB_CACHE_DIRECTORY": str(root)}
        timeout = settings_of(context.services).scan_timeout_s
        for argv in ([program, "scan", "source", "-r", "--offline-vulnerabilities", "--format", "json", str(path)],
                     [program, "--experimental-offline", "--format", "json", "-r", str(path)]):
            out = await asyncio.to_thread(probe.run, argv, timeout, env)
            if out.code in (0, 1) and out.out.strip().startswith("{"):
                return osvdb.parse_osv_scanner(json.loads(out.out)), "osv-scanner (offline database)"
        return None

    def _report(self, context, matches, missing, program, source, a, notes, count=None) -> ToolResult:
        findings = readers.vulnerability_findings(matches, source)
        if not matches and not missing:
            findings.append(Finding("vulnerabilities", "No known vulnerability in the checked packages", OK,
                                    f"{count} packages" if count else "", program))
        files = []
        if a.get("sarif") and matches:
            target = _output(context, f"vulnerabilities_{Path(source).stem or 'scan'}", ".sarif")
            target.write_text(json.dumps(osvdb.to_sarif(matches), indent=1), encoding="utf-8")
            files.append(target)
        payload = _findings_payload(findings, source=source, program=program, packages=count,
                                    notes=notes or None)
        if missing:
            payload["missing_databases"] = missing
            payload["hint"] = ("No offline database for: " + ", ".join(missing) + ". sec_vulndb download asks the "
                               "user's OK once; until then those packages are NOT checked.")
        return _finish(context, payload, files)


class SecVulnDbTool(_SecTool):
    name = "sec_vulndb"
    description = defs.VULNDB_DESCRIPTION
    input_schema = defs.VULNDB_SCHEMA
    annotations = defs.VULNDB_ANNOTATIONS

    async def act(self, action, a, context):
        from engine.domains.computing.security.agent import OSV
        wanted = [e for e in a.get("ecosystems") or [] if e in osvdb.DOWNLOADABLE]
        if not wanted:
            raise ValueError("ecosystems: one or more of " + ", ".join(osvdb.DOWNLOADABLE))
        refusal = await online.ensure_online(context, OSV, "download of the vulnerability database: "
                                             + ", ".join(wanted))
        if refusal:
            return ToolResult.failure(refusal)
        settings = settings_of(context.services)
        services: SettingsView = context.services
        root = osvdb.db_dir(services.settings)
        done, failed = [], {}
        async with httpx.AsyncClient(timeout=settings.download_timeout_s, transport=TRANSPORT,
                                     headers={"User-Agent": USER_AGENT}, follow_redirects=False) as client:
            for ecosystem in wanted:
                target = osvdb.zip_path(root, ecosystem)
                try:
                    size = await _download(client, osvdb.download_url(ecosystem), target,
                                           int(settings.max_download_mb) * 1_000_000)
                    await asyncio.to_thread(osvdb.build_index, root, ecosystem)
                    done.append({"ecosystem": ecosystem, "mb": round(size / 1e6, 1)})
                except (httpx.HTTPError, OSError, ValueError) as exc:
                    failed[ecosystem] = str(exc)[:200]
        return _finish(context, {"downloaded": done, "failed": failed, "database": str(root),
                                 "note": "Matching is now offline (sec_vulns scan)."})


async def _download(client: httpx.AsyncClient, url: str, target: Path, limit: int) -> int:
    """Streams url into target (a .part file renamed at the end: an interrupted download never looks complete;
    engine/core/platform/bounded_download.py removes our own partial download on any failure)."""
    import zipfile

    from engine.core.platform.bounded_download import DownloadTooLarge, download_to_file

    def zip_only(partial: Path) -> None:
        if not zipfile.is_zipfile(partial):
            raise ValueError("the download is not a zip archive")

    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        _, size = await download_to_file(client, url, target, partial=target.with_suffix(".part"), max_bytes=limit,
                                         validate=zip_only, chunk_size=None)
    except DownloadTooLarge:
        raise ValueError(f"larger than security_agent.max_download_mb ({limit // 1_000_000} MB)") from None
    return size


# --------------------------------------------------------------------------- #
# Malware and hardening
# --------------------------------------------------------------------------- #

class SecMalwareTool(_SecTool):
    name = "sec_malware"
    path_scope = PATH_SCOPE_READ
    description = defs.MALWARE_DESCRIPTION
    input_schema = defs.MALWARE_SCHEMA
    operations, operation_key = defs.MALWARE_OPERATIONS, "action"
    annotations = defs.MALWARE_ANNOTATIONS

    def always_confirm(self, arguments, context):
        return str(arguments.get("action") or "") == "scan"

    def permission_summary(self, arguments):
        return f"Malware scan (report only, nothing removed): {arguments.get('path') or '?'}"

    async def act(self, action, a, context):
        probe = main_tools.PROBE_FACTORY()
        windows = probe.os_name == "windows"
        timeout = settings_of(context.services).scan_timeout_s
        if action == "status":
            if windows:
                out = await asyncio.to_thread(probe.powershell, scanners.DEFENDER_STATUS)
                return _finish(context, {"program": "Microsoft Defender (Get-MpComputerStatus)",
                                         "status": audit._json_list(out.out)[:1] or out.err.strip()[:300]})
            problem = _require(context, "clamav")
            if problem:
                return ToolResult.failure(problem)
            out = await asyncio.to_thread(probe.run, [dependencies._program("clamscan"), "--version"])
            return _finish(context, {"program": "ClamAV", **scanners.parse_clamav_version(out.out),
                                     "hint": "signatures are updated by freshclam (run by the user or its service)"})
        if action != "scan":
            raise ValueError("action must be status or scan")
        path = _user_file(a.get("path"), context)
        if windows:
            program = scanners.find_mpcmdrun()
            if not program:
                return ToolResult.failure(_require(context, "defender") or "Microsoft Defender (MpCmdRun.exe) not "
                                          "found")
            await context.status(f"Microsoft Defender: scanning {path}")
            out = await asyncio.to_thread(probe.run, scanners.defender_argv(program, str(path)), timeout)
            data, used = scanners.parse_mpcmdrun(out.text), "Microsoft Defender (MpCmdRun -DisableRemediation)"
        else:
            problem = _require(context, "clamav")
            if problem:
                return ToolResult.failure(problem)
            await context.status(f"ClamAV: scanning {path}")
            out = await asyncio.to_thread(probe.run, scanners.clamscan_argv(str(path),
                                                                            dependencies._program("clamscan")), timeout)
            data, used = scanners.parse_clamscan(out.text), "ClamAV clamscan"
        if out.code == 124:
            data["timed_out"] = f"stopped after {timeout:.0f} s (security_agent.scan_timeout_s): partial result"
        findings: list[Finding] = []
        for item in data["detections"]:
            findings.append(Finding("malware", f"Detected: {item['signature']}", RISK, item.get("path", ""), used,
                                    risk="a file matches a malware signature (false positives exist)",
                                    fix="do not open it; check it, then move it to quarantine or CarlEgid's trash "
                                        "only with the user's OK",
                                    verify="scan the same path again"))
        if not data["detections"]:
            findings.append(Finding("malware", "No malware found", OK, json.dumps(data.get("summary", {})), used))
        return _finish(context, _findings_payload(findings, program=used, path=str(path),
                                                  scan_summary=data.get("summary"), timed_out=data.get("timed_out")))


class SecHardeningTool(_SecTool):
    name = "sec_hardening"
    description = defs.HARDENING_DESCRIPTION
    input_schema = defs.HARDENING_SCHEMA
    operations, operation_key = defs.HARDENING_OPERATIONS, "action"
    annotations = defs.HARDENING_ANNOTATIONS

    def always_confirm(self, arguments, context):
        return True

    def permission_summary(self, arguments):
        return f"Run the {arguments.get('action') or '?'} security check (read-only audit of this computer)"

    async def act(self, action, a, context):
        probe = main_tools.PROBE_FACTORY()
        timeout = settings_of(context.services).scan_timeout_s
        if action == "lynis":
            problem = _require(context, "lynis")
            if problem:
                return ToolResult.failure(problem)
            stamp = time.strftime("%Y%m%d_%H%M")
            report, log = _output(context, f"lynis-report_{stamp}", ".dat"), _output(context, f"lynis_{stamp}", ".log")
            out = await asyncio.to_thread(probe.run, scanners.lynis_argv(dependencies._program("lynis"), report, log),
                                          timeout)
            text = report.read_text(encoding="utf-8", errors="replace") if report.is_file() else ""
            data = scanners.parse_lynis_report(text) if text else scanners.parse_lynis_log(out.text)
            _, findings, _ = readers.read_security_file(report, text or out.text,
                                                        "lynis_report" if text else "lynis_log")
            files = [p for p in (report, log) if p.is_file()]
            return _finish(context, _findings_payload(
                findings, program="Lynis " + data.get("lynis_version", ""), hardening_index=data["hardening_index"],
                full_check=f"sudo lynis audit system --report-file {report}   (then sec_read on the report)"), files)
        if action == "rkhunter":
            if probe.os_name != "linux":
                raise ValueError("rkhunter runs on Linux; on macOS use lynis")
            problem = _require(context, "rkhunter")
            if problem:
                return ToolResult.failure(problem)
            out = await asyncio.to_thread(probe.run, scanners.rkhunter_argv(dependencies._program("rkhunter")),
                                          timeout)
            data = scanners.parse_rkhunter(out.text)
            if data["needs_root"]:
                return _finish(context, {"program": "rkhunter", "needs_root": True,
                                         "full_check": "sudo rkhunter --check --sk --rwo   (or read "
                                                       "/var/log/rkhunter.log with sec_read after a run)"})
            _, findings, _ = readers.read_security_file(Path("rkhunter.log"), out.text, "rkhunter_log")
            return _finish(context, _findings_payload(findings, program="rkhunter"))
        raise ValueError("action must be lynis or rkhunter")


# --------------------------------------------------------------------------- #
# Home network
# --------------------------------------------------------------------------- #

def _mask_bits(mask: str) -> int:
    value = int(mask, 16) if mask.startswith("0x") else sum(bin(int(p)).count("1") for p in mask.split("."))
    return bin(value).count("1") if mask.startswith("0x") else value


def _local_networks(probe: Probe) -> tuple[list[str], list[dict]]:
    if probe.os_name == "windows":
        nets = probe.powershell("Get-NetIPAddress -AddressFamily IPv4 | ForEach-Object { \"$($_.IPAddress)/"
                                "$($_.PrefixLength)\" }").out
        neighbours = probe.run(["arp", "-a"]).out
    elif probe.os_name == "macos":
        raw = probe.run(["ifconfig"]).out
        import re
        nets = "\n".join(f"{ip}/{_mask_bits(mask)}" for ip, mask in
                         re.findall(r"inet (\d+\.\d+\.\d+\.\d+) netmask (0x[0-9a-f]+)", raw))
        neighbours = probe.run(["arp", "-a"]).out
    else:
        nets = probe.run(["ip", "-o", "-4", "addr", "show"]).out
        neighbours = probe.run(["ip", "neigh"]).out
    return netscan.local_networks(nets), netscan.parse_neighbours(neighbours, probe.os_name)


class SecNetScanTool(_SecTool):
    name = "sec_netscan"
    description = defs.NETSCAN_DESCRIPTION
    input_schema = defs.NETSCAN_SCHEMA
    operations, operation_key = defs.NETSCAN_OPERATIONS, "action"
    annotations = defs.NETSCAN_ANNOTATIONS

    def always_confirm(self, arguments, context):
        return str(arguments.get("action") or "") == "scan"

    def permission_summary(self, arguments):
        return (f"Scan of the home network {arguments.get('target') or '?'} with nmap "
                f"({arguments.get('profile') or 'devices'}: no attack, a normal connection to each port)")

    async def act(self, action, a, context):
        probe = main_tools.PROBE_FACTORY()
        if action == "networks":
            networks, neighbours = await asyncio.to_thread(_local_networks, probe)
            return _finish(context, {"networks": networks, "known_devices": neighbours[:200],
                                     "source": "ip addr / ip neigh" if probe.os_name == "linux" else "arp -a",
                                     "note": "devices this computer has talked to recently; a scan (sec_netscan "
                                             "scan, asks the user) finds the others"})
        if action != "scan":
            raise ValueError("action must be networks or scan")
        settings = settings_of(context.services)
        try:
            target = netscan.check_target(str(a.get("target") or ""), int(settings.max_scan_hosts))
        except netscan.TargetRefused as exc:
            return ToolResult.failure(f"Scan refused: {exc}. Nothing was sent.")
        problem = _require(context, "nmap")
        if problem:
            return ToolResult.failure(problem)
        profile = str(a.get("profile") or "devices")
        argv = netscan.nmap_argv(profile, target, int(a.get("top_ports") or settings.top_ports))
        argv[0] = dependencies._program("nmap")
        await context.status(f"nmap ({profile}) on {target}")
        out = await asyncio.to_thread(probe.run, argv, float(settings.scan_timeout_s))
        if not out.out.strip().startswith("<?xml") and "<nmaprun" not in out.out:
            return ToolResult.failure(f"nmap did not produce a report: {out.err.strip()[:300]}")
        saved = _output(context, f"nmap_{profile}_{target.replace('/', '_').replace(':', '-')}", ".xml")
        saved.write_text(out.out, encoding="utf-8")
        scan = netscan.parse_nmap_xml(out.out)
        _, findings, _ = readers.read_security_file(saved, out.out, "nmap_xml")
        hosts = [{k: v for k, v in h.items() if v not in ("", [])} for h in scan["hosts"]][:256]
        return _finish(context, {**_findings_payload(findings, program="nmap", target=target, profile=profile),
                                 "hosts": hosts, "report": saved.name,
                                 **({"timed_out": True} if out.code == 124 else {})}, [saved])


# --------------------------------------------------------------------------- #
# Password exposure
# --------------------------------------------------------------------------- #

class SecPasswordTool(_SecTool):
    name = "sec_password"
    description = defs.PASSWORD_DESCRIPTION
    input_schema = defs.PASSWORD_SCHEMA
    annotations = defs.PASSWORD_ANNOTATIONS

    def redact_arguments(self, arguments, context):
        masked = {k: "••••••" for k in ("password", "sha1") if arguments.get(k)}
        return {**arguments, **masked} if masked else None

    def remote_destination(self, arguments, context):
        return "Have I Been Pwned (api.pwnedpasswords.com): 5 characters of the password's SHA-1 hash"

    def permission_summary(self, arguments):
        return "Password exposure check (Have I Been Pwned, k-anonymity: only 5 hash characters are sent)"

    def audit_summary(self, result):
        return result.output[:200]

    async def act(self, action, a, context):
        from engine.domains.computing.security.agent import HIBP
        password, given = str(a.get("password") or ""), str(a.get("sha1") or "").strip()
        if not password and not given:
            raise ValueError("give password or sha1")
        prefix, suffix = pwned.split_hash(given or pwned.sha1_hex(password))
        password = given = ""                              # nothing of the secret is kept past this line
        refusal = await online.ensure_online(context, HIBP, "check of 5 characters of a password hash")
        if refusal:
            return ToolResult.failure(refusal)
        settings = settings_of(context.services)
        async with httpx.AsyncClient(timeout=settings.hibp_timeout_s, transport=TRANSPORT, follow_redirects=False,
                                     headers={"User-Agent": USER_AGENT, "Add-Padding": "true"}) as client:
            try:
                response = await client.get(pwned.RANGE_URL.format(prefix=prefix))
                response.raise_for_status()
            except httpx.HTTPError as exc:
                return ToolResult.failure(f"Have I Been Pwned not reachable: {type(exc).__name__}")
        count = pwned.count_in_range(response.text, suffix)
        verdict = ({"exposed": True, "times_seen": count,
                    "advice": "change this password everywhere it is used, never reuse it, use a password manager "
                              "and turn on two-factor authentication"}
                   if count else {"exposed": False, "times_seen": 0,
                                  "advice": "not in known breaches; that does not make a weak password strong"})
        return _finish(context, {**verdict, "source": "Have I Been Pwned Pwned Passwords (k-anonymity range API)",
                                 "sent": "5 characters of the SHA-1 hash"})


MAIN_TOOLS = (SecAuditTool,)
AGENT_TOOLS = (SecReadTool, SecVulnsTool, SecVulnDbTool, SecMalwareTool, SecHardeningTool, SecNetScanTool,
               SecPasswordTool)
