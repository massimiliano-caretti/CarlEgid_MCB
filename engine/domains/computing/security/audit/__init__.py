"""
The security audit of THIS computer: read-only checks, one reader per operating system, each finding with its
evidence, risk, fix and verification (probe.Finding).

  ports       listening TCP / UDP ports and the process behind each (Linux `ss -tulpnH`, Windows
              Get-NetTCPConnection / Get-NetUDPEndpoint, macOS `lsof -nP`); a port open to the whole network is a
              warning, a risky service (Telnet, SMB, RDP, VNC, databases, a model server) open to it a risk.
  firewall    Linux ufw (/etc/ufw/ufw.conf, `ufw status`), firewalld (`firewall-cmd --state`), nftables
              (`nft list ruleset`); Windows Get-NetFirewallProfile; macOS the application firewall (socketfilterfw).
  updates     Linux unattended-upgrades (APT::Periodic) or dnf-automatic; Windows the Windows Update policy and
              service; macOS the SoftwareUpdate preferences.
  remote      SSH server settings (sshd_config and its Include files: root login, password login, empty passwords)
              and remote desktop (Windows RDP + NLA; macOS Screen Sharing / Remote Login).
  encryption  disk encryption: LUKS (lsblk), BitLocker (Get-BitLockerVolume), FileVault (fdesetup).
  admins      administrator accounts: sudo / wheel / admin groups and UID 0 (Linux), the Administrators group by SID
              (Windows), the admin group (macOS).
  startup     startup items: XDG autostart, enabled systemd services and the user's crontab (Linux), Win32_StartupCommand
              (Windows), LaunchAgents / LaunchDaemons (macOS); a program started from a temporary or hidden folder
              is suspicious.

Many checks need administrator rights for the full picture: without them the finding says "unknown" with the
command to run as administrator, never a guess.
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: ports, accounts, encryption, firewall, remote, updates, runner. Every name of the
# old module stays importable from here: its imports, then its definitions (re-exports).
import json
import plistlib
import re
from pathlib import PurePosixPath
from typing import Callable

from engine.domains.computing.security.probe import INFO, OK, RISK, UNKNOWN, WARNING, Finding, Probe

from engine.domains.computing.security.audit.ports import (
    ALL_INTERFACES,
    EPHEMERAL_UDP,
    INFO_PORTS,
    NOTED_PORTS,
    RISKY_PORTS,
    WINDOWS_PORTS,
    _is_loopback,
    _json_list,
    _multicast,
    _port_fix,
    _split_address,
    check_ports,
    listening_ports,
    parse_lsof,
    parse_netstat,
    parse_ss,
    parse_windows_ports,
)
from engine.domains.computing.security.audit.accounts import (
    SUSPICIOUS_PLACES,
    _admin_count,
    check_admins,
    check_startup,
    parse_desktop_entry,
    parse_group_file,
    suspicious_command,
    uid_zero,
)
from engine.domains.computing.security.audit.encryption import (
    _mounts,
    check_encryption,
    lsblk_encryption,
)
from engine.domains.computing.security.audit.firewall import (
    _linux_firewall,
    check_firewall,
    parse_firewall_profiles,
    parse_socketfilterfw,
    parse_stealth,
    parse_ufw_conf,
    parse_ufw_status,
)
from engine.domains.computing.security.audit.remote import (
    SSHD_DEFAULTS,
    check_remote,
    parse_sshd_config,
    sshd_findings,
)
from engine.domains.computing.security.audit.updates import (
    check_updates,
    parse_apt_periodic,
)
from engine.domains.computing.security.audit.runner import (
    CHECKS,
    RUNNERS,
    run_audit,
)
