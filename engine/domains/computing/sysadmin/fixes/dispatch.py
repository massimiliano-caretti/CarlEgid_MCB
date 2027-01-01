"""plan(): the entry point that turns (action, arguments) into a Plan."""

from __future__ import annotations

from pathlib import Path


from engine.domains.computing.sysadmin.fixes.common import (
    SERVICE_ACTIONS, PACKAGE_ACTIONS, ACTIONS, TECHNICIAN_ACTIONS, FixError, Plan,
)
from engine.domains.computing.sysadmin.fixes.software import (
    _service_plan, _package_plan,
)
from engine.domains.computing.sysadmin.fixes.maintenance import (
    _vacuum_plan, _lock_plan, _dns_plan, _dhcp_plan, _reload_plan, _kill_plan, _repair_packages_plan,
    _repair_system_plan,
)
from engine.domains.computing.sysadmin.fixes.config_edit import (
    _edit_plan,
)


# --------------------------------------------------------------------------- #
# Entry point
# --------------------------------------------------------------------------- #

def plan(os_name: str, action: str, args: dict, workspace: Path | None = None) -> Plan:
    if action not in ACTIONS:
        raise FixError(f"unknown action '{action}'. The actions: {', '.join(ACTIONS)}")
    if action in SERVICE_ACTIONS:
        return _service_plan(os_name, action, args)
    if action in PACKAGE_ACTIONS:
        return _package_plan(os_name, action, args)
    if action in TECHNICIAN_ACTIONS:                   # the technician's fixes: imported only when one is asked
        from engine.domains.computing.sysadmin.technician import fix_plans

        return fix_plans.plan(os_name, action, args)
    builders = {"vacuum_journal": _vacuum_plan, "release_lock": _lock_plan, "flush_dns": _dns_plan,
                "renew_dhcp": _dhcp_plan, "reload_connection": _reload_plan, "end_process": _kill_plan,
                "repair_packages": _repair_packages_plan, "repair_system": _repair_system_plan}
    if action == "edit_config":
        return _edit_plan(os_name, args, workspace)
    return builders[action](os_name, args)
