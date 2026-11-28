"""The HAESPHomeCheckTool tool."""

from __future__ import annotations

import re

from engine.domains.everyday.homeassistant.access import OWNER_ONLY
from engine.tools.framework.base import PATH_SCOPE_READ, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.framework.domain_tool import DomainTool

from engine.domains.everyday.homeassistant.tools.common import GROUP
from engine.core.platform.processes import communicate
from engine.core.service_views import SettingsView


class HAESPHomeCheckTool(DomainTool):
    name = "ha_esphome_check"
    group = GROUP
    read_only = False
    path_scope = PATH_SCOPE_READ
    description = ("Validate an ESPHome YAML on this computer with the ESPHome program (`esphome config`, when "
                   "installed; availability: see doctor); nothing is compiled or flashed. Runs with the network closed "
                   "unless the YAML names remote sources (packages, external components) and the user allows the "
                   "download. Returns the verdict and the error lines only (the resolved configuration holds "
                   "secrets). To summarise the YAML: ha_files.")
    annotations = ToolAnnotations(destructive_hint=False)
    input_schema = {"type": "object", "properties": {"path": {"type": "string", "description": "The ESPHome "
                                                                                              "YAML file"}},
                    "required": ["path"]}

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        import asyncio

        from engine.domains.framework import dependencies, online
        from engine.domains.everyday.homeassistant.agent import AGENT
        from engine.domains.everyday.homeassistant import esphome

        if context.restricted:
            return ToolResult.failure(OWNER_ONLY)
        services: SettingsView = context.services
        problem = dependencies.require(AGENT, ["esphome"], services.settings)
        if problem:
            return ToolResult.failure(problem)
        program = dependencies.check([d for d in AGENT.dependencies if d.key == "esphome"],
                                     services.settings)[0].found
        path = self.target_paths(arguments, context)[0]
        if not path.is_file():
            return ToolResult.failure(f"not a file: {path}")
        # offline unless the user allows the downloads the configuration names (engine/domains/everyday/homeassistant/esphome.py)
        try:
            sources = esphome.remote_sources(path)
        except ValueError:
            sources = []                                 # unreadable YAML: the program reports it, offline
        environment = esphome.offline_environment()
        if sources:
            refused = await online.ensure_online(context, esphome.ESPHOME_SOURCES,
                                                 f"{path.name}: " + "; ".join(sources[:6])[:400])
            if refused:
                return ToolResult.failure(esphome.refusal(path, sources, refused))
            environment = None                           # allowed: the program may fetch what it names
        process = await asyncio.create_subprocess_exec(program, "config", str(path), cwd=str(path.parent),
                                                       stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                                                       env=environment)
        try:
            output, _ = await communicate(process, timeout=300)   # killed and reaped on the limit and on a Stop
        except asyncio.TimeoutError:
            return ToolResult.failure("esphome config did not finish in 5 minutes")
        text = output.decode("utf-8", "replace")
        verdict = "VALID" if process.returncode == 0 else f"NOT VALID (exit code {process.returncode})"
        # the program prints the resolved configuration, secrets included: only the verdict and the error lines
        errors = [line for line in text.splitlines() if re.search(r"error|invalid|failed|\[source", line, re.I)]
        return ToolResult(f"ESPHome ({program}): {verdict}\n" + "\n".join(errors[:60]))
