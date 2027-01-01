"""
Tools of the "sysadmin" domain agent (engine/domains/computing/sysadmin/agent.py; the logic in engine/domains/computing/sysadmin).

Diagnosis (read-only, run in the ENGINE, not in the run_shell sandbox, so they see the real services, logs, devices
and package managers; fixed argv lists, bounded output, each result says which program it used):

  sys_overview   OS / kernel / uptime / CPU / memory / swap / load / top processes / GPU / system disk  (main loop)
  sys_services   failed services, or one service: state, last exit, recent log lines                  (main loop)
  sys_logs       errors and warnings of a time window, summarised (counts + distinct messages)
  sys_disks      usage, inodes, biggest folders, SMART, file-system errors, space that could be freed
  sys_network    interfaces, routes, DNS, gateway, a name lookup, listening ports, a target host / port
  sys_packages   package managers, versions, pending updates, broken / held packages, locks
  sys_hardware   PCI / USB devices, missing drivers, kernel modules
  sys_boot       last boots, boot time per service, errors of the previous boot
  sys_config     a configuration file read, parsed and redacted

Fixes: sys_fix, a CLOSED list of typed actions (engine/domains/computing/sysadmin/fixes/). Every call shows its preview (exact
command, what changes, how to undo it, the risk) in the explicit per-action confirmation of the destructive guard
("Approve all", full access and allow rules never answer it), is refused where nobody can confirm (automations,
channels, the API, network users), gets administrator rights only through the OS's own dialog (CarlEgid never
handles a password), is written to the audit log with its undo, and is followed by the same diagnosis that found the
problem: the result says FIXED only when that re-check passes.
"""

from __future__ import annotations

import asyncio

from engine.core.i18n import localization_fields, mark, msg
from engine.security.guards.destructive_model import Assessment
from engine.domains.computing.sysadmin import tool_schemas as defs
from engine.tools.framework.base import PATH_SCOPE_READ, PATH_SCOPE_WRITE, PermissionPlan, ToolContext, ToolResult, truncate
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.framework.lazy_exports import lazy_exports
from engine.domains.computing.sysadmin import main_tools
from engine.domains.computing.sysadmin.main_tools import (  # noqa: F401  (re-exported: every old name stays here)
    DATA_NOTE, GROUP, MAX_OUTPUT, SysOverviewTool, SysServicesTool, _agent, _Diagnosis, _missing_hints, _render)
from engine.core.service_views import PermissionsSandbox, SettingsView

AGENT_NAME = "sysadmin"
T_SYS_FIX = mark("System change ({action}): {target}")
T_SYS_WARNING = mark("⚠ This changes the system of this computer. Read the command, what it changes, how to undo it "
                     "and the risk before confirming: it is never approved automatically.")
T_SYS_SUMMARY = mark("Change the system of this computer: {action} {target}")
REFUSED_UNATTENDED = ("REFUSED: sys_fix changes the system only in a chat turn with the user at the CarlEgid window "
                      "(never from automations, scheduled tasks, Telegram, the API or a network user). Tell the user "
                      "the fix and its exact command instead.")


# The main-loop tools, the diagnosis base and the shared helpers live in main_tools.py (I217 M2 g); os_name is read
# from there at every access, so a test replaces it on main_tools (one place for every sysadmin tool).
__getattr__, __dir__ = lazy_exports(__name__, {"engine.domains.computing.sysadmin.main_tools": ("os_name",)})


def _settings(context: ToolContext):
    from engine.core.settings import SysadminSettings

    services: SettingsView = context.services
    return getattr(services.settings, "sysadmin", None) or SysadminSettings()


class SysLogsTool(_Diagnosis):
    name = "sys_logs"
    description = defs.LOGS_DESCRIPTION
    annotations = defs.LOCAL_READ
    input_schema = defs.LOGS_SCHEMA

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.computing.sysadmin import logs

        hours = arguments.get("hours") or _settings(context).log_hours
        report = await asyncio.to_thread(logs.collect, main_tools.os_name(), hours,
                                         str(arguments.get("priority") or "warning"),
                                         str(arguments.get("unit") or ""), str(arguments.get("match") or ""))
        return await _render(report)


class SysDisksTool(_Diagnosis):
    name = "sys_disks"
    description = defs.DISKS_DESCRIPTION
    annotations = defs.LOCAL_READ
    path_scope = PATH_SCOPE_READ
    path_arguments = ("path",)
    input_schema = defs.DISKS_SCHEMA

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.computing.sysadmin import disks

        case = await main_tools.technician_case(self.name, arguments, context)    # DI26: only with the switch on
        if case is not None:
            return case
        seconds = arguments.get("seconds") or _settings(context).scan_seconds
        report = await asyncio.to_thread(disks.collect, main_tools.os_name(), str(arguments.get("mode") or "usage"),
                                         str(arguments.get("path") or ""), seconds)
        return await _render(report)


class SysNetworkTool(_Diagnosis):
    name = "sys_network"
    description = defs.NETWORK_DESCRIPTION
    annotations = defs.NETWORK_ANNOTATIONS
    input_schema = defs.NETWORK_SCHEMA

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.computing.sysadmin import network

        case = await main_tools.technician_case(self.name, arguments, context)    # DI26: only with the switch on
        if case is not None:
            return case
        report = await asyncio.to_thread(network.collect, main_tools.os_name(), str(arguments.get("target") or ""),
                                         arguments.get("port"))
        return await _render(report)


class SysPackagesTool(_Diagnosis):
    name = "sys_packages"
    description = defs.PACKAGES_DESCRIPTION
    annotations = defs.PACKAGES_ANNOTATIONS
    input_schema = defs.PACKAGES_SCHEMA

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.computing.sysadmin import packages

        return await _render(await asyncio.to_thread(packages.collect, main_tools.os_name(),
                                                     str(arguments.get("package") or "")))


class SysHardwareTool(_Diagnosis):
    name = "sys_hardware"
    description = defs.HARDWARE_DESCRIPTION
    annotations = defs.LOCAL_READ
    input_schema = defs.HARDWARE_SCHEMA

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.computing.sysadmin import hardware

        case = await main_tools.technician_case(self.name, arguments, context)    # DI26: only with the switch on
        if case is not None:
            return case
        return await _render(await asyncio.to_thread(hardware.collect, main_tools.os_name(),
                                                     str(arguments.get("module") or "")))


class SysBootTool(_Diagnosis):
    name = "sys_boot"
    description = defs.BOOT_DESCRIPTION
    annotations = defs.LOCAL_READ
    input_schema = defs.EMPTY

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.computing.sysadmin import boot

        return await _render(await asyncio.to_thread(boot.collect, main_tools.os_name()))


class SysConfigTool(_Diagnosis):
    name = "sys_config"
    description = defs.CONFIG_DESCRIPTION
    annotations = defs.LOCAL_READ
    path_scope = PATH_SCOPE_READ
    path_arguments = ("path",)
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    input_schema = defs.CONFIG_SCHEMA

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.computing.sysadmin import configs
        from engine.tools.framework.base import resolve_target

        raw = str(arguments.get("path") or "").strip()
        if not raw:
            return ToolResult.failure("give the path of the file")
        path = resolve_target(raw, context.code_root)
        if not path.is_file():
            return ToolResult.failure(f"{path} is not a file")
        report = await asyncio.to_thread(configs.read, main_tools.os_name(), path)
        return ToolResult(truncate(configs.render(report) + "\n" + DATA_NOTE, MAX_OUTPUT + 4000))


# --------------------------------------------------------------------------- #
# sys_fix
# --------------------------------------------------------------------------- #

def _technician_holds_root(context: ToolContext, arguments: dict) -> bool:
    from engine.domains.computing.sysadmin.technician import entry

    return entry.holds_root(context, dict(arguments))


def _technician_review(system: str, plan, arguments: dict):
    from engine.domains.computing.sysadmin.technician import entry

    return entry.review(system, plan, dict(arguments))


class SysFixAssessment(Assessment):
    """The confirmation of one sys_fix action: the guard's Assessment with the system-change warning."""

    def preview(self) -> dict:
        warning = msg(T_SYS_WARNING)
        return {**super().preview(), "warning": warning, **localization_fields(warning, "warning_")}


class SysFixTool(DomainTool):
    name = "sys_fix"
    group = GROUP
    read_only = False
    owner_only = True
    path_scope = PATH_SCOPE_WRITE           # edit_config's path: the user's path rules (a deny refuses it) apply
    description = defs.FIX_DESCRIPTION
    annotations = defs.FIX_ANNOTATIONS
    input_schema = defs.FIX_SCHEMA
    operations, operation_key = defs.FIX_OPERATIONS, "action"

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return True

    def always_confirm(self, arguments: dict, context: ToolContext) -> bool:
        return True                                   # a real change of this computer: never approved automatically

    def permission_plan(self, arguments: dict, context: ToolContext):
        # the tool shows ONE explicit confirmation with the full preview right before acting
        return PermissionPlan(confirms_itself=True)

    def permission_summary(self, arguments: dict) -> str:
        target = arguments.get("name") or arguments.get("package") or arguments.get("pid") or arguments.get("path") or \
            arguments.get("interface") or arguments.get("connection") or arguments.get("size") or ""
        return msg(T_SYS_SUMMARY, action=str(arguments.get("action") or "?"), target=str(target))

    def _audit(self, context: ToolContext, details: dict, outcome: str, summary: str) -> None:
        try:
            services: PermissionsSandbox = context.services
            services.audit.record(f"{AGENT_NAME}:sys_fix", details, outcome, summary, context.conversation_id,
                                          context.user_id, agent=AGENT_NAME)
        except Exception:
            pass

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.computing.sysadmin import commands, elevation, fixes
        from engine.domains.computing.sysadmin.redact import redact_text

        permissions = getattr(context.services, "permissions", None)
        if permissions is not None and hasattr(permissions, "take_deferred"):
            permissions.take_deferred(context.conversation_id, self.name, arguments)   # this dialog replaces it
        if not _settings(context).fixes:
            return ToolResult.failure("system fixes are turned off (sysadmin.fixes: false): give the user the fix and "
                                      "its command instead")
        if getattr(context, "restricted", False) or not getattr(context, "interactive", False):
            return ToolResult.failure(REFUSED_UNATTENDED)
        system = main_tools.os_name()
        action = str(arguments.get("action") or "")
        technician = _settings(context).technician
        if action in fixes.TECHNICIAN_ACTIONS and not technician:
            return ToolResult.failure(f"{action} is a fix of the Linux technician, which is off (sysadmin.technician)"
                                      ": give the user the fix and its command instead")
        try:
            plan = await asyncio.to_thread(fixes.plan, system, action, dict(arguments), context.workspace)
            if technician:                            # DI26: a disk cleanup shows the space it frees first
                plan = await asyncio.to_thread(_technician_review, system, plan, arguments)
        except fixes.FixError as exc:
            return ToolResult.failure(f"{action}: {exc}")
        try:
            return await self._apply(plan, system, arguments, context, commands, elevation, redact_text)
        finally:
            if plan.cleanup is not None:
                try:
                    plan.cleanup()
                except OSError:
                    pass

    async def _apply(self, plan, system: str, arguments: dict, context: ToolContext, commands, elevation,
                     redact_text) -> ToolResult:
        from engine.security.guards.destructive_guard import confirm_assessment
        from engine.security.guards.destructive_model import SEVERITY_FULL, Finding

        elevated = (elevation.Elevated([], "none (CarlEgid writes the file itself)", shown=f"edit {plan.target}")
                    if plan.local is not None else elevation.wrap(system, plan.steps, plan.admin))
        technician = _settings(context).technician
        if technician and plan.admin and elevated.steps and _technician_holds_root(context, arguments):
            manual = elevation.manual_command(plan.steps, system)        # DI26: root is the owner's, never ours
            elevated = elevation.Elevated([], "never by CarlEgid while a technician case is open", manual=manual,
                                          shown=manual)
        shown = elevated.shown or "; ".join(commands.display(step) for step in plan.steps)
        details = {"action": plan.action, "target": plan.target, "command": shown[:1500], "undo": plan.undo,
                   "admin": elevated.method}
        preview = [f"Command: {shown[:600]}", f"What changes: {plan.changes}", f"Undo: {plan.undo}",
                   f"Risk: {plan.risk}", f"Administrator rights: {elevated.method}", *plan.details]
        if not elevated.steps and plan.local is None:
            self._audit(context, details, "denied", "not run: no administrator dialog available")
            return ToolResult(f"NOT RUN: {plan.action} needs administrator rights and no administrator dialog is "
                              f"available here ({elevated.method}). Give the user this command to run in a terminal "
                              f"(it asks for their password there; CarlEgid never handles passwords):\n"
                              f"{elevated.manual}\nWhat it changes: {plan.changes}\nUndo: {plan.undo}\nRisk: "
                              f"{plan.risk}\n" + "\n".join(plan.details) + "\nAfter the user ran it, re-check with "
                              "the same diagnosis tool.")
        finding = Finding({"uninstall": "uninstall", "kill": "kill"}.get(plan.kind, "system"), shown[:400],
                          msg(T_SYS_FIX, action=plan.action, target=plan.target), SEVERITY_FULL, preview[:40],
                          targets=[])
        refusal = await confirm_assessment(self, arguments, context, SysFixAssessment([finding]))
        if refusal is not None:
            self._audit(context, details, "denied", refusal.output[:300])
            return refusal
        await context.status(f"sys_fix {plan.action}: {plan.target}")
        outputs: list[str] = []
        failure = ""
        if plan.local is not None:
            failure = await asyncio.to_thread(plan.local)
        else:
            for step in elevated.steps:
                result = await asyncio.to_thread(commands.run, step, plan.timeout)
                outputs.append((result.stdout + "\n" + result.stderr).strip())
                if not result.ok:
                    if elevation.refused(result):
                        self._audit(context, details, "denied", "administrator dialog refused")
                        return ToolResult.failure(
                            f"the administrator dialog ({elevated.method}) was refused or cancelled: nothing was "
                            "changed. Do not retry it or work around it: tell the user.")
                    failure = result.problem()
                    break
        plan.output = "\n".join(outputs)
        passed, recheck = await asyncio.to_thread(plan.recheck)
        _missing_hints(recheck)
        outcome = "ok" if passed and not failure else "error"
        details["recheck"] = "passed" if passed else "failed"
        case = ""
        if technician:
            from engine.domains.computing.sysadmin.technician import entry

            case = entry.note_fix(context, dict(arguments), outcome, plan.undo)
        self._audit(context, details, outcome, (failure or ("fixed" if passed else "re-check failed"))[:300])
        tail = redact_text(plan.output.strip())[-2500:]
        head = ("FIXED: the re-check passed." if passed and not failure else
                f"NOT FIXED: the command failed ({failure})." if failure else
                "NOT FIXED: the command ran but the re-check still shows the problem.")
        text = (f"{head}\nAction: {plan.action} on {plan.target}\nCommand run: {shown[:600]}\nAdministrator rights: "
                f"{elevated.method}\nUndo: {plan.undo}\n" + (f"Output (end):\n{tail}\n" if tail else "")
                + f"Re-check:\n{recheck.render()}\n"
                + (f"Technician: this was the {case} case's fix; run its diagnosis tool again (no arguments) to "
                   "verify the case.\n" if case else "") + DATA_NOTE)
        return ToolResult(truncate(text, MAX_OUTPUT), ok=passed and not failure)


MAIN_TOOLS = (SysOverviewTool, SysServicesTool)
AGENT_TOOLS = (SysLogsTool, SysDisksTool, SysNetworkTool, SysPackagesTool, SysHardwareTool, SysBootTool,
               SysConfigTool, SysFixTool)
