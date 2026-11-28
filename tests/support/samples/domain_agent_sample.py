"""
A tiny domain agent used ONLY by the tests of the domain-agent framework (engine/domains/framework). It shows every part
of a declaration (scripts/dev/DOMAIN_AGENT_GUIDE.md): triggers IT / EN, file detectors, an agent-only tool that checks
its dependencies and asks the online consent, a keyword-only main-loop tool, a playbook file, dependencies with
install hints per OS and an online service that needs the user's OK.
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework import dependencies, online
from engine.domains.framework.spec import ENGINE, PATH, PROGRAM, Dependency, DomainAgent, OnlineService
from engine.tools.framework.base import Tool, ToolContext, ToolResult

SKY_CLOUD = OnlineService("skycloud", "SkyCloud (test service)", "star charts from the cloud", consent=True,
                          note="test service: nothing is really contacted")
WEATHER = OnlineService("skyweather", "SkyWeather (test service)", "cloud cover forecast", consent=False)


class SkyChartTool(Tool):
    """Agent-only tool: exists only in the sample agent's runs."""
    name = "sky_chart"
    group = "science"
    read_only = True
    description = "Star chart of a constellation (test tool of the sample domain agent)."
    input_schema = {"type": "object", "properties": {"constellation": {"type": "string"},
                                                    "online": {"type": "boolean"}},
                  "required": ["constellation"]}

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        problem = dependencies.require(AGENT, ["skyengine"], context.services.settings)
        if problem:
            return ToolResult.failure(problem)
        if arguments.get("online"):
            refusal = await online.ensure_online(context, SKY_CLOUD, "chart of " + str(arguments["constellation"]))
            if refusal:
                return ToolResult.failure(refusal)
        return ToolResult(f"chart of {arguments['constellation']}: 7 stars")


class SkyMissingTool(Tool):
    """Agent-only tool whose program is never installed: shows the 'not installed: ask the user' message."""
    name = "sky_render"
    group = "science"
    read_only = True
    description = "Renders a sky map (needs a program that is not installed)."
    input_schema = {"type": "object", "properties": {}, "required": []}

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        problem = dependencies.require(AGENT, ["skyrender"], context.services.settings)
        return ToolResult.failure(problem) if problem else ToolResult("rendered")


class SkyPeekTool(Tool):
    """Main-loop tool (a simple read that stays available without delegating): keyword-only."""
    name = "sky_peek"
    group = "science"
    read_only = True
    description = "Name of the brightest star of a constellation (test tool)."
    input_schema = {"type": "object", "properties": {"constellation": {"type": "string"}}, "required": ["constellation"]}

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        return ToolResult("Polaris")


AGENT = DomainAgent(
    name="skywatch",
    label="Sky Watch",
    description="observes the night sky: constellations, telescopes, star charts and observing nights",
    triggers=("telescopio", "telescope", "costellazione", "constellation", "re:\\bstar ?charts?\\b"),
    files=(".skyw", "*_sky.csv"),
    examples=("which constellations can I see tonight with my telescope?",
              "quali costellazioni vedo stasera col telescopio?"),
    tools=("read_file", "delegate_task", "find_tools"),        # the last two are always removed from its runs
    agent_tools=(SkyChartTool, SkyMissingTool),
    playbook=Path(__file__).with_name("domain_agent_sample_playbook.md"),
    models=("sky-model:1b",),
    main_tools=(SkyPeekTool,),
    main_keywords=r"brightest star|stella più luminosa",
    dependencies=(
        Dependency("skyengine", "Sky engine (json module)", ENGINE, "json", "computes the charts", "PSF-2.0",
                   {"any": "already part of Python"}),
        Dependency("skyrender", "SkyRender", PROGRAM, "carlegid-skyrender-not-installed", "renders sky maps",
                   "GPL-3.0", {"linux": "sudo apt install skyrender", "windows": "winget install SkyRender.SkyRender",
                               "macos": "brew install skyrender"}, url="https://example.org/skyrender"),
        Dependency("skyatlas", "Sky atlas data", PATH, "~/.carlegid-sky-atlas-not-there", "offline star atlas",
                   "CC-BY-4.0", url="https://example.org/atlas"),
        Dependency("skywin", "SkyWin", PROGRAM, "skywin", "Windows-only renderer", "freeware",
                   {"windows": "winget install SkyWin"}, oses=("windows",)),
    ),
    online=(SKY_CLOUD, WEATHER),
    file_formats=("SKYW (read / write)", "CSV star lists"),
    auto_tools=("sky_chart", "sky_peek"),
)
