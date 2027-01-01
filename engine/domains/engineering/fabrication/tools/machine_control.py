"""The FabMachineControlTool tool."""

from __future__ import annotations

import asyncio
from pathlib import Path

from engine.core.i18n import msg
from engine.domains.framework.operation_specs import obj
from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec
from engine.domains.framework.domain_tool import DomainTool

from engine.domains.engineering.fabrication.tools.common import _json, _machine, _path, _session, fabrication_settings


def print_preflight(file: Path, declared: dict | None) -> tuple[list[str], list[str]]:
    """
    The check of a G-code before it is uploaded AND started on a declared machine: (problems, what was checked).
    Any problem stops the call. The file is analysed as fab_gcode does (engine/domains/engineering/fabrication/gcode.py), with the kind
    detected from the file itself: a CNC / laser job sent to a printer (or a print to a CNC) is refused, so are the
    problems the analysis finds (extruding moves outside the declared bed, a CNC rapid into the stock, travel past
    the machine) and hotend / bed temperatures above the machine's limits (declared max_hotend_c / max_bed_c, else
    the usual limits). A resin printer takes sliced layer files, not G-code moves: nothing to analyse.
    """
    from engine.domains.engineering.fabrication import FabricationError
    from engine.domains.engineering.fabrication.gcode import BED_LIMIT_C, HOTEND_LIMIT_C, Machine, analyse

    declared = declared or {}
    expected = str(declared.get("kind") or "fdm")
    if expected == "resin":
        return [], ["resin printer: layer files are not analysed"]
    size = declared.get("size_mm")
    try:
        report = analyse(file, Machine(size_mm=tuple(float(v) for v in size) if size else None))
    except (FabricationError, OSError, ValueError) as exc:
        return [f"the file could not be analysed ({exc})"], []
    problems = list(report.problems)
    if report.kind != expected:
        problems.insert(0, f"the file is a {report.kind} job but '{declared.get('name') or 'the machine'}' is "
                           f"declared as {expected}")
    checked = [f"job kind {report.kind}"]
    if size:
        checked.append(f"moves within the declared size {list(size)} mm")
    else:
        checked.append("bed size NOT checked (declare size_mm of the machine with fab_workshop)")
    if report.kind == "fdm":
        bed_limit = float(declared.get("max_bed_c") or BED_LIMIT_C)
        hotend_limit = float(declared.get("max_hotend_c") or HOTEND_LIMIT_C)
        for key, value in report.temperatures.items():
            limit = bed_limit if key == "bed" else hotend_limit
            if value > limit:
                problems.append(f"{key} set to {value:g} C, above the machine's limit of {limit:g} C (a printer "
                                "rated for more: declare max_hotend_c / max_bed_c with fab_workshop)")
        checked.append(f"temperatures within {hotend_limit:g} C (hotend) / {bed_limit:g} C (bed)")
    return problems, checked


class FabMachineControlTool(DomainTool):
    name = "fab_machine_control"
    group = "computer"
    owner_only = True
    outward = True            # always asks (permission_manager always_ask): full access / "always allow" do not apply
    description = ("Drive a REAL printer declared with fab_workshop over its HTTP API (OctoPrint, Moonraker / "
                   "Klipper, PrusaLink): start, pause, resume or cancel its job, or print_file (upload a G-code and "
                   "start it). Every call opens a confirmation dialog for the user (neither full access nor a saved "
                   "permission skips it), and it is refused unless user_asked is true, the fabrication.machine_control "
                   "setting is on and the turn is an interactive chat (never automations, schedules or remote "
                   "channels). print_file first checks the G-code (job kind against the machine kind, moves within "
                   "the declared size, temperatures within the declared or usual limits) and sends nothing when the "
                   "check fails. Moonraker start resumes the loaded file; PrusaLink starts only through print_file. "
                   "An address outside the home network needs the user's online consent. Only call it when the user "
                   "asked for this action and is at the machine; to read the state use fab_machine. GRBL / LinuxCNC "
                   "/ Bambu are not driven.")
    input_schema = {"type": "object", "properties": {
        "machine": {"type": "string", "description": "Name of the machine declared with fab_workshop"},
        "action": {"type": "string", "enum": ["start", "pause", "resume", "cancel", "print_file"],
                   "description": "The command sent to the machine"},
        "path": {"type": "string", "description": "print_file: the G-code to upload and print (workspace-relative "
                 "or absolute path)"},
        "user_asked": {"type": "boolean", "description": "true only if the user explicitly asked for this action"}},
        "required": ["machine", "action", "user_asked"]}
    operation_key = "action"
    operations = {**{name: OperationSpec(f"{name.capitalize()} the current job", obj())
                     for name in ("start", "pause", "resume", "cancel")},
                  "print_file": OperationSpec("Pre-flight check, upload the G-code and start printing it",
                                              obj({}, ("path",)))}
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False,
                                  open_world_hint=True)
    path_scope = "file_read"

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return True                                    # even with an "auto" policy

    def permission_summary(self, arguments: dict) -> str:
        action = str(arguments.get("action") or "")
        target = f" the file {arguments.get('path')}" if action == "print_file" else " the current job"
        return msg("MOVE A REAL MACHINE: {action}{target} on '{machine}'. Be at the machine before you allow it.",
                   action=action, target=target, machine=str(arguments.get("machine") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.fabrication import FabricationError

        if not fabrication_settings(context).machine_control:
            return ToolResult.failure("machine control is turned off (fabrication.machine_control: false)")
        if not arguments.get("user_asked"):
            return ToolResult.failure("a machine is started, paused or stopped only when the user asks for it")
        if not getattr(context, "interactive", False):
            return ToolResult.failure("machines are controlled only in a chat turn with the user present (never from "
                                      "automations, schedules or remote channels)")
        action = str(arguments.get("action") or "")
        file = None
        checked: list[str] = []
        if action == "print_file":
            try:
                file = _path(arguments, context)
            except (FabricationError, OSError) as exc:
                return ToolResult.failure(str(exc))
            problems, checked = await asyncio.to_thread(
                print_preflight, file, _machine(context, str(arguments.get("machine") or "")))
            if problems:
                return ToolResult.failure("Not sent: the pre-flight check of the G-code failed — "
                                          + "; ".join(problems) + ". Nothing was uploaded or started.")
        client, refusal = await _session(context, str(arguments.get("machine") or ""), f"{action} on a machine")
        if client is None:
            return ToolResult.failure(refusal)
        try:
            async with client:
                result = await client.control(action, file)
        except FabricationError as exc:
            return ToolResult.failure(str(exc))
        if checked:
            result["preflight"] = checked
        result["reminder"] = ("stay near the machine: never leave a running printer or CNC unattended; the "
                              "thermal-runaway protection must stay enabled")
        return ToolResult(_json(result))
