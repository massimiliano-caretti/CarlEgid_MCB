"""The ElecPackagesTool tool."""

from __future__ import annotations


from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.engineering.electronics.tools.common import (
    MAX_RESULT_CHARS,
    _AsyncElecTool,
    _json,
    arduino_dirs,
    electronics_settings,
)
from engine.domains.engineering.electronics.tools.tool_specs import PACKAGES_SPECS
from engine.domains.engineering.electronics.tools import common as _common_module   # patched names: read at call time


# --------------------------------------------------------------------------- #
# elx_packages
# --------------------------------------------------------------------------- #

class ElecPackagesTool(_AsyncElecTool):
    name = "elx_packages"
    group = "computer"
    description = (
        "arduino-cli board cores and libraries: list (installed ones, offline), search (the core / library index, "
        "downloaded over the network after the user's online OK), install (a core vendor:arch[@version] or a "
        "library Name[@version] downloaded and installed into arduino-cli's folders: only when the user asked "
        "(user_asked), confirmed in a dialog, after the online OK). Needs arduino-cli installed (availability: "
        "doctor / capability discovery); it runs in the task sandbox, with the network on only for search and "
        "install. Returns arduino-cli's listing (JSON text), the search results, or the install output. Use it when "
        "elx_build reports a missing core or header; to compile use elx_build.")
    input_schema = {"type": "object", "properties": {
        "action": {"type": "string", "enum": list(PACKAGES_SPECS), "description": "list, search or install"},
        "what": {"type": "string", "enum": ["core", "lib"], "description": "Board cores or libraries"},
        "query": {"type": "string", "description": "search: words to look for (letters, digits, spaces, . : + -)"},
        "spec": {"type": "string", "description": "install: esp32:esp32@3.0.7 or 'DHT sensor library@1.4.6'"},
        "boards_url": {"type": "string", "format": "uri",
                       "description": "install core, third-party: its https package_*_index.json URL"},
        "user_asked": {"type": "boolean", "description": "install: true only if the user explicitly asked for it"}},
        "required": ["action", "what"]}
    operations = PACKAGES_SPECS
    operation_key = "action"
    annotations = ToolAnnotations(read_only_hint=False, idempotent_hint=False, open_world_hint=True)

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return arguments.get("action") == "install"

    def permission_summary(self, arguments: dict) -> str:
        if arguments.get("action") == "install":
            return msg("DOWNLOAD AND INSTALL the Arduino {what} {spec} (into arduino-cli's folders).",
                       what=str(arguments.get("what") or ""), spec=str(arguments.get("spec") or ""))
        return msg("Arduino cores / libraries: {action}", action=str(arguments.get("action") or ""))

    async def run_async(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.engineering.electronics.agent import ARDUINO_INDEX
        from engine.domains.framework.online import ensure_online
        from engine.domains.engineering.electronics import ElectronicsError, arduino

        settings = electronics_settings(context)
        cli, problem = _common_module._program(context, "arduino_cli", settings.arduino_cli)
        if not cli:
            raise ElectronicsError(problem)
        action, what = str(arguments.get("action") or ""), str(arguments.get("what") or "")
        if what not in ("core", "lib"):
            raise ElectronicsError("what: core or lib")
        timeout = float(settings.process_timeout_s)
        if action == "list":
            run = await _common_module._sandboxed(context, [cli, what, "list", "--format", "json"], arduino_dirs(), [], 60,
                                   f"arduino-cli {what} list")
            return ToolResult(truncate(run.output.strip(), MAX_RESULT_CHARS), ok=run.code == 0)
        if action == "search":
            command = arduino.search_command(cli, what, str(arguments.get("query") or ""))
            refusal = await ensure_online(context, ARDUINO_INDEX, f"search the Arduino {what} index")
            if refusal:
                return ToolResult.failure(refusal)
            run = await _common_module._sandboxed(context, command, arduino_dirs(), arduino_dirs(), timeout,
                                   f"arduino-cli {what} search", network=True)
            if run.code != 0:
                return ToolResult.failure(truncate(run.output.strip(), 2000))
            return ToolResult(_json({"results": arduino.parse_search(run.output, what)}))
        if action == "install":
            if not arguments.get("user_asked"):
                return ToolResult.failure("cores and libraries are installed only when the user asks for it")
            command = arduino.install_command(cli, what, str(arguments.get("spec") or ""),
                                              str(arguments.get("boards_url") or ""))
            refusal = await ensure_online(context, ARDUINO_INDEX, f"download {arguments.get('spec')}")
            if refusal:
                return ToolResult.failure(refusal)
            await context.status(msg("Installing {spec}", spec=str(arguments.get("spec") or "")))
            run = await _common_module._sandboxed(context, command, arduino_dirs(), arduino_dirs(), timeout,
                                   f"arduino-cli {what} install", network=True)
            return ToolResult(_json({"installed": run.code == 0, "spec": arguments.get("spec"),
                                     "output": truncate(run.output.strip(), 3000),
                                     "record": "tell the user: the install is described in docs/OPTIONAL_COMPONENTS.md"}),
                              ok=run.code == 0)
        raise ElectronicsError("action: list, search, install")
