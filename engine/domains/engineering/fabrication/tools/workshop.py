"""The FabWorkshopTool tool."""

from __future__ import annotations


from engine.domains.framework.operation_specs import obj
from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec

from engine.domains.engineering.fabrication.tools.common import _FabTool, _json, _output, _workshop_path
from engine.core.service_views import SettingsView


# --------------------------------------------------------------------------- #
# fab_workshop
# --------------------------------------------------------------------------- #

WORKSHOP_ACTIONS = ("list", "set_machine", "remove_machine", "machine_key", "add_stock", "use_stock", "remove_stock",
                    "add_task", "task_done", "due", "remove_task", "add_tool", "remove_tool", "export_tool_table")


def _t(kind: str, text: str, **extra) -> dict:
    return {"type": kind, "description": text, **extra}


MACHINE_OBJECT = {"type": "object", "description": "set_machine: the machine's fields (merged into a machine of "
                  "the same name); the API key is never stored here (action machine_key)", "properties": {
    "name": _t("string", "Machine name (omitted: the top-level name)"),
    "kind": _t("string", "Machine kind", enum=["fdm", "resin", "cnc", "laser"]),
    "make": _t("string", "Manufacturer"), "model": _t("string", "Model"),
    "size_mm": {"type": "array", "items": {"type": "number", "exclusiveMinimum": 0}, "minItems": 3,
                "description": "Build volume or travel [x, y, z], mm"},
    "nozzle_mm": _t("number", "Nozzle diameter, mm"),
    "controller": _t("string", "Firmware / controller; network status and control work with octoprint, "
                     "moonraker / klipper, prusalink", enum=["marlin", "klipper", "moonraker", "octoprint",
                                                             "prusalink", "bambu", "grbl", "fluidnc", "linuxcnc",
                                                             "mach3", "other"]),
    "address": _t("string", "Network address of the controller, http(s)://host[:port]"),
    "power_w": _t("number", "Average power draw, W (energy cost)"),
    "spindle_min_rpm": _t("number", "Spindle minimum, rpm"), "spindle_max_rpm": _t("number", "Spindle maximum, rpm"),
    "spindle_power_w": _t("number", "Spindle power, W"),
    "rigidity": _t("string", "CNC rigidity (light: desktop 3018-style, medium: hobby router, rigid: steel mill)",
                   enum=["light", "medium", "rigid"]),
    "accel_mm_s2": _t("number", "Acceleration, mm/s2 (G-code time estimate)"),
    "rapid_mm_min": _t("number", "CNC rapid rate, mm/min"), "max_feed_mm_min": _t("number", "Maximum feed, mm/min"),
    "laser_power_w": _t("number", "Laser optical power, W"),
    "camera_url": _t("string", "Snapshot URL of the machine's camera"), "notes": _t("string", "Free notes"),
    "max_hotend_c": _t("number", "Hotend temperature limit, C (checked before a print is started)"),
    "max_bed_c": _t("number", "Bed temperature limit, C (checked before a print is started)")},
    "required": ["kind"]}
TOOL_OBJECT = {"type": "object", "description": "add_tool: the CNC tool (replaces the one with the same number)",
               "properties": {
    "number": _t("integer", "Tool number (T / pocket)"), "diameter_mm": _t("number", "Diameter, mm"),
    "flutes": _t("integer", "Flutes", default=2), "type": _t("string", "Tool type", default="end mill"),
    "material": _t("string", "Tool material", default="carbide"),
    "length_offset_mm": _t("number", "Length offset, mm", default=0.0),
    "comment": _t("string", "Comment (120 characters kept)")},
    "required": ["number", "diameter_mm"]}
WORKSHOP_PROPERTIES = {
    "action": _t("string", "What to do (each action's arguments: find_tools 'fab_workshop <action>')",
                 enum=list(WORKSHOP_ACTIONS), default="list"),
    "name": _t("string", "The entry's name: machine (set_machine, remove_machine, machine_key), spool / bottle "
               "(add_stock, use_stock, remove_stock), maintenance task (add_task, task_done, remove_task), or the "
               "tool number (remove_tool)"),
    "machine": MACHINE_OBJECT,
    "material": _t("string", "add_stock: material (PLA, PETG, standard resin...)"),
    "colour": _t("string", "add_stock: colour"), "brand": _t("string", "add_stock: brand"),
    "grams": _t("number", "add_stock: filament remaining, g"),
    "ml": _t("number", "add_stock: resin remaining, ml (makes the entry a resin bottle)"),
    "price": _t("number", "add_stock: price paid, in the configured currency"),
    "amount": _t("number", "use_stock: amount used, g or ml (the entry's unit)", exclusiveMinimum=0),
    "every_hours": _t("number", "add_task: interval in machine hours"),
    "every_days": _t("number", "add_task: interval in days"),
    "machine_name": _t("string", "add_task: the machine of the task (its hours count in due)"),
    "hours_now": _t("number", "add_task / task_done: the machine's hour counter now"),
    "machine_hours": {"type": "object", "additionalProperties": {"type": "number"},
                      "description": "due: hour counter now per machine name, e.g. {\"Ender 3\": 812}"},
    "note": _t("string", "task_done: what was done (300 characters kept)"),
    "tool": TOOL_OBJECT,
}
_NAME_ONLY = obj({"name": WORKSHOP_PROPERTIES["name"]}, ("name",))
WORKSHOP_SPECS = {
    "list": OperationSpec("Everything declared: machines, inventory, maintenance, tools", obj()),
    "set_machine": OperationSpec("Declare or update a machine", obj({}, ("machine",))),
    "remove_machine": OperationSpec("Remove a machine", _NAME_ONLY),
    "machine_key": OperationSpec("Where to save the machine's API key (says whether one is present)", _NAME_ONLY),
    "add_stock": OperationSpec("Add or replace a spool (grams) or resin bottle (ml)", obj({}, ("name", "material"))),
    "use_stock": OperationSpec("Subtract what a print used; warns when the spool runs low",
                               obj({}, ("name", "amount"))),
    "remove_stock": OperationSpec("Remove a spool / bottle", _NAME_ONLY),
    "add_task": OperationSpec("Add or update a maintenance task (every_hours and / or every_days)",
                              obj({}, ("name",))),
    "task_done": OperationSpec("Mark a task done now (logged)", _NAME_ONLY),
    "due": OperationSpec("Tasks due now by days, and by hours for the machines in machine_hours", obj()),
    "remove_task": OperationSpec("Remove a maintenance task", _NAME_ONLY),
    "add_tool": OperationSpec("Add or replace a CNC tool in the library", obj({}, ("tool",))),
    "remove_tool": OperationSpec("Remove a CNC tool by number", obj({"name": {
        "type": ["string", "integer"], "description": "The tool number"}}, ("name",))),
    "export_tool_table": OperationSpec("Write the tool library as a LinuxCNC tool table (a new tool*.tbl) in the outputs",
                                       obj()),
}


class FabWorkshopTool(_FabTool):
    name = "fab_workshop"
    group = "general"
    description = ("The user's workshop as CarlEgid keeps it (a JSON file per user in CarlEgid's data): machines "
                   "(kind fdm / resin / cnc / laser, size, controller, network address, power, spindle range, "
                   "rigidity, temperature limits), filament / resin inventory, maintenance calendar (intervals in "
                   "hours and / or days, due tasks) and the CNC tool library (exported as a LinuxCNC .tbl to the "
                   "chat's outputs). The other fab_ tools read the declared machines for their limits. Actions that "
                   "add, use, mark done or remove change that file; remove_* delete the entry. machine_key only says "
                   "where to put a printer's API key: never pass a key to this tool. Each action's arguments: "
                   "find_tools 'fab_workshop <action>'. Offline.")
    input_schema = {"type": "object", "properties": WORKSHOP_PROPERTIES}
    operation_key = "action"
    operations = WORKSHOP_SPECS
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False,
                                  open_world_hint=False)

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.fabrication import FabricationError, configs, workshop
        from engine.domains.engineering.fabrication.machines import key_store

        path = _workshop_path(context)
        action = str(arguments.get("action") or "list")
        name = str(arguments.get("name") or "")
        if action == "list":
            return ToolResult(_json(workshop.load(path)))
        if action == "set_machine":
            raw = dict(arguments.get("machine") or {})
            raw.setdefault("name", name)
            return ToolResult(_json({"saved": workshop.set_machine(path, raw)}))
        if action == "machine_key":
            if not name:
                raise FabricationError("name the machine")
            services: SettingsView = context.services
            store = key_store(services.settings.paths.data_dir, name)
            return ToolResult(_json({"machine": name, "key_present": bool(store.token()),
                                     "how": f"save the API key (OctoPrint / Moonraker; for PrusaLink its password, "
                                            f"or user:password) as the only line "
                                            f"of {store.path} (readable only by you), or set the environment "
                                            f"variable {store.env_var}. Never paste it in the chat."}))
        if action in ("remove_machine", "remove_stock", "remove_task", "remove_tool"):
            section = {"remove_machine": "machines", "remove_stock": "inventory", "remove_task": "maintenance",
                       "remove_tool": "tools"}[action]
            if section == "tools":
                data = workshop.load(path)
                data.setdefault("tools", [])
                before = len(data["tools"])
                data["tools"] = [t for t in data["tools"] if str(t.get("number")) != name]
                workshop.save(path, data)
                return ToolResult(_json({"removed": before != len(data["tools"])}))
            return ToolResult(_json({"removed": workshop.remove_entry(path, section, name)}))
        if action == "add_stock":
            return ToolResult(_json({"saved": workshop.add_stock(path, arguments)}))
        if action == "use_stock":
            return ToolResult(_json(workshop.use_stock(path, name, float(arguments.get("amount") or 0))))
        if action == "add_task":
            raw = dict(arguments)
            raw["machine"] = str(arguments.get("machine_name") or "")
            return ToolResult(_json({"saved": workshop.add_task(path, raw)}))
        if action == "task_done":
            hours = arguments.get("hours_now")
            return ToolResult(_json(workshop.task_done(path, name, float(hours) if hours is not None else None,
                                                       str(arguments.get("note") or ""))))
        if action == "due":
            hours = {str(k): float(v) for k, v in (arguments.get("machine_hours") or {}).items()}
            return ToolResult(_json({"due": workshop.due(workshop.load(path), hours)}))
        if action == "add_tool":
            tool = dict(arguments.get("tool") or {})
            if not tool.get("number") or not tool.get("diameter_mm"):
                raise FabricationError("a tool needs number and diameter_mm")
            data = workshop.load(path)
            data.setdefault("tools", [])
            data["tools"] = [t for t in data["tools"] if int(t.get("number")) != int(tool["number"])]
            data["tools"].append({"number": int(tool["number"]), "diameter_mm": float(tool["diameter_mm"]),
                                  "flutes": int(tool.get("flutes") or 2), "type": str(tool.get("type") or "end mill"),
                                  "material": str(tool.get("material") or "carbide"),
                                  "length_offset_mm": float(tool.get("length_offset_mm") or 0.0),
                                  "comment": str(tool.get("comment") or "")[:120]})
            workshop.save(path, data)
            return ToolResult(_json({"tools": data["tools"]}))
        if action == "export_tool_table":
            tools = workshop.load(path).get("tools") or []
            if not tools:
                raise FabricationError("the tool library is empty (add_tool first)")
            text = configs.write_tool_table([{"T": t["number"], "P": t["number"], "D": t["diameter_mm"],
                                              "Z": t.get("length_offset_mm", 0.0),
                                              "comment": f"{t.get('type')} {t.get('flutes')}F {t.get('comment', '')}"}
                                             for t in tools])
            target = _output(context, "tool", ".tbl")
            target.write_text(text, encoding="utf-8")
            return ToolResult(_json({"written": str(target), "tools": len(tools)}), files=[target])
        raise FabricationError(f"action must be one of {', '.join(WORKSHOP_ACTIONS)}")
