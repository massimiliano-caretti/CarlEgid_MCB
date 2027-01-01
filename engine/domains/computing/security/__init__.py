"""
Defensive security of the user's OWN computers and home network (the "security" domain agent,
engine/domains/computing/security/agent.py; its tools are in engine/domains/computing/security/tools.py).

  probe       Finding (evidence, risk, fix, how to verify) and Probe: the only door to the system (fixed argv lists,
              no shell, bounded output and time, cancellable through engine/core/platform/processes.py; files read as text).
              Tests replace it with recorded outputs.
  audit       the audit of this computer, one parser per OS: listening ports and their process, firewall, automatic
              updates, SSH / remote desktop, disk encryption, administrator accounts, startup items.
  versions    version ordering of the package ecosystems (PyPI, SemVer, Debian, RPM-like, generic).
  osvdb       the OSV vulnerability database kept OFFLINE (downloaded once with the user's OK), the matching of
              packages against it, osv-scanner / SBOM / SARIF readers and the SARIF writer.
  netscan     the scan of the HOME network only: private address ranges, never a public address; nmap XML parser.
  scanners    ClamAV / Microsoft Defender malware scans, Lynis and rkhunter hardening checks (programs and reports).
  pwned       the Have I Been Pwned k-anonymity check: only 5 characters of the SHA-1 hash leave the computer.
  readers     the files of the field (nmap XML, Lynis report, ClamAV log, SARIF, CycloneDX / SPDX, osv-scanner JSON,
              sshd_config, nftables .nft, ufw rules) read into findings.

Nothing here attacks, changes or deletes anything: fixes are proposed with their command and applied only by the
sysadmin agent's confirmed fix tool, or by the user.
"""
