"""The ElecBenchTool tool."""

from __future__ import annotations


from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.engineering.electronics.tools.common import _AsyncElecTool, _json, _path, electronics_settings
from engine.domains.engineering.electronics.tools.tool_specs import BENCH_SPECS
from engine.core.service_views import SettingsView, ToolCatalogue


# --------------------------------------------------------------------------- #
# elx_bench
# --------------------------------------------------------------------------- #

class ElecBenchTool(_AsyncElecTool):
    name = "elx_bench"
    group = "general"
    path_scope = "file_read"
    description = (
        "The user's parts inventory and project notebooks, kept by CarlEgid per user in its data folder "
        "(electronics/bench_<user>.json). Parts: list_parts, add_part (adds to the quantity of a matching part; "
        "set_quantity replaces it), use_part (subtracts), remove_part (deletes the entry: only when the user asks, "
        "confirmed in a dialog every time), missing (a BOM, or a project's BOM, against the inventory: what to "
        "buy). Projects: new_project, add_entry (a dated note / measurement / file / photo / version / code / bom "
        "entry; a version entry copies the file at path into CarlEgid's data folder), show_project, list_projects. "
        "price_lookup searches the web for a part's price and stock, only when electronics.parts_lookup is on and "
        "after the user's online OK. Values match loosely (4k7 = 4.7k = 4700). Returns JSON. For component values "
        "and codes use elx_compute.")
    input_schema = {"type": "object", "properties": {
        "action": {"type": "string", "enum": list(BENCH_SPECS), "description": "What to do"},
        "part": {"type": "string", "description": "Part type: resistor, LED, ESP32 DevKit, DHT22..."},
        "value": {"type": ["string", "number"], "description": "Part value (4k7, 100n, ATmega328P); add_entry "
                                                             "measurement: the measured number"},
        "package": {"type": "string", "description": "Package (0805, THT, TO-220...)"},
        "quantity": {"type": "integer", "default": 1, "description": "add_part / use_part: how many"},
        "set_quantity": {"type": "boolean", "description": "add_part: replace the stored quantity instead of "
                                                          "adding to it"},
        "location": {"type": "string", "description": "add_part: where it is kept (drawer, box...)"},
        "notes": {"type": "string", "description": "add_part: free notes"},
        "project": {"type": "string", "description": "Project name (projects, missing)"},
        "board": {"type": "string", "description": "new_project: the board used"},
        "description": {"type": "string", "description": "new_project: what the project is"},
        "kind": {"type": "string", "enum": ["note", "measurement", "file", "photo", "version", "code", "bom", ""],
                 "default": "note", "description": "add_entry: entry kind ('' = note)"},
        "text": {"type": "string", "description": "add_entry: the entry text"},
        "unit": {"type": "string", "description": "add_entry measurement: the unit (V, mA, degC...)"},
        "path": {"type": "string", "description": "add_entry: the file the entry refers to (version: copied)"},
        "bom": {"type": "array", "description": "missing / add_entry bom: the parts list",
                "items": {"type": "object", "description": "One BOM row", "properties": {
                    "part": {"type": "string", "description": "Part type"},
                    "value": {"type": ["string", "number"], "description": "Part value"},
                    "quantity": {"type": "integer", "default": 1, "description": "How many"},
                    "package": {"type": "string", "description": "Package"}}}}},
        "required": ["action"]}
    operations = BENCH_SPECS
    operation_key = "action"
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False,
                                  open_world_hint=True)

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return arguments.get("action") == "remove_part"     # deletes an entry of the user's inventory

    def always_confirm(self, arguments: dict, context: ToolContext) -> bool:
        # nothing of the user's is deleted without their explicit OK: full access / "always allow" do not apply
        return arguments.get("action") == "remove_part"

    def permission_summary(self, arguments: dict) -> str:
        if arguments.get("action") == "remove_part":
            part = " ".join(str(arguments.get(k) or "") for k in ("part", "value", "package")).strip()
            return msg("Remove {part} from your parts inventory", part=part or "?")
        return super().permission_summary(arguments)

    async def run_async(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.electronics import ElectronicsError, bench

        action = str(arguments.get("action") or "")
        services: SettingsView = context.services
        data_dir = services.settings.paths.data_dir
        path = bench.path_for(data_dir, context.user_id)
        if action == "price_lookup":
            return await self._prices(arguments, context)
        if action == "list_parts":
            return ToolResult(_json({"parts": bench.load(path)["parts"]}))
        if action == "add_part":
            return ToolResult(_json(bench.add_part(path, arguments)))
        if action == "use_part":
            return ToolResult(_json(bench.use_part(path, str(arguments.get("part") or ""),
                                                   str(arguments.get("value") or ""),
                                                   int(arguments.get("quantity") or 1),
                                                   str(arguments.get("package") or ""))))
        if action == "remove_part":
            removed = bench.remove_part(path, str(arguments.get("part") or ""), str(arguments.get("value") or ""),
                                        str(arguments.get("package") or ""))
            return ToolResult(_json({"removed": removed}), ok=removed)
        if action == "missing":
            data = bench.load(path)
            rows = arguments.get("bom")
            if not rows and arguments.get("project"):
                rows = bench.show_project(data, str(arguments["project"]))["bom"]
            if not rows:
                raise ElectronicsError("give a bom list or a project with a BOM")
            return ToolResult(_json(bench.missing(data, list(rows))))
        if action == "new_project":
            return ToolResult(_json(bench.new_project(path, {"name": arguments.get("project"),
                                                             "board": arguments.get("board"),
                                                             "description": arguments.get("description")})))
        if action == "add_entry":
            source = _path(arguments, context, required=False)
            raw = {k: arguments.get(k) for k in ("kind", "text", "value", "unit", "bom")}
            return ToolResult(_json(bench.add_entry(path, str(arguments.get("project") or ""), raw, data_dir,
                                                    context.user_id, source)))
        if action == "show_project":
            return ToolResult(_json(bench.show_project(bench.load(path), str(arguments.get("project") or ""))))
        if action == "list_projects":
            return ToolResult(_json({"projects": [{"name": p["name"], "board": p.get("board", ""),
                                                   "entries": len(p["entries"]), "created": p.get("created")}
                                                  for p in bench.load(path)["projects"]]}))
        raise ElectronicsError("unknown action")

    async def _prices(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.electronics.agent import PARTS_SERVICE
        from engine.domains.framework.online import ensure_online

        if not electronics_settings(context).parts_lookup:
            return ToolResult.failure("the online parts price / stock lookup is off (electronics.parts_lookup: false): "
                                      "the user can turn it on in settings")
        part = " ".join(str(arguments.get(k) or "") for k in ("part", "value", "package")).strip()
        if not part:
            return ToolResult.failure("which part?")
        refusal = await ensure_online(context, PARTS_SERVICE, f"price and stock of {part}")
        if refusal:
            return ToolResult.failure(refusal)
        services: ToolCatalogue = context.services
        search = services.tools.get("web_search")
        if search is None:
            return ToolResult.failure("web search is not available")
        return await search.run({"query": f"{part} price stock datasheet", "max_results": 8}, context)
