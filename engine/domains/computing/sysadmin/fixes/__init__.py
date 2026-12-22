"""
The CLOSED list of fixes sys_fix can apply. Each action is a fixed argv template per OS (and package manager) whose
few arguments are validated first: no free text ever reaches a shell. plan() turns (action, arguments) into a Plan:

  steps     the exact commands (run elevated together when the action needs administrator rights)
  changes   what it changes, in plain words, shown in the confirmation
  undo      how to undo it (or why it cannot be undone), written to the audit log with the result
  risk      what could go wrong
  recheck   the SAME diagnosis that finds the problem (sys_services, sys_packages, sys_disks, sys_network...), run
            after the fix: the answer may say "fixed" only when it passes

Nothing here deletes a user file: freeing space has actions only for system caches (package cache, journal, unused
packages); edit_config keeps the original as <file>.carlegid-bak (a free name, never overwritten).
"""

# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: common, software, maintenance, config_edit, dispatch. Every name of the old module
# stays importable from here: its imports, then its definitions (re-exports).
import difflib
import os
import re
import stat
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from engine.domains.computing.sysadmin import commands, configs, packages, rechecks, services
from engine.domains.computing.sysadmin.redact import redact
from engine.domains.computing.sysadmin.report import Report
from engine.storage.output_names import free_file

from engine.domains.computing.sysadmin.fixes.common import (
    SERVICE_ACTIONS, PACKAGE_ACTIONS, ACTIONS, TECHNICIAN_ACTIONS, INTERFACE_PATTERN, CONNECTION_PATTERN, SIZE_PATTERN,
    MIN_JOURNAL_BYTES,
    PROTECTED_PROCESSES, ADMIN_MANAGERS, CONFIG_KINDS_EDITABLE, LONG_TIMEOUT_S, FixError, Plan, _wait_until, _ps,
    _manager, _package, _service, free_backup_name,
)
from engine.domains.computing.sysadmin.fixes.software import (
    _service_plan, _install_argv, _remove_argv, _simulate, _package_plan,
)
from engine.domains.computing.sysadmin.fixes.maintenance import (
    _vacuum_plan, _lock_plan, _dns_plan, _network_check, _dhcp_plan, _reload_plan, _process_info, carlegid_pids,
    _kill_plan, _repair_packages_plan, _repair_system_plan,
)
from engine.domains.computing.sysadmin.fixes.config_edit import (
    _validator, _edit_plan,
)
from engine.domains.computing.sysadmin.fixes.dispatch import (
    plan,
)
