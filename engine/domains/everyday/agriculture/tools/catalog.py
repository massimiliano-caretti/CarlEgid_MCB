"""The lists of the tools (registration)."""

from __future__ import annotations



from engine.domains.everyday.agriculture.tools.compute import AgriComputeTool
from engine.domains.everyday.agriculture.tools.garden import AgriGardenTool
from engine.domains.everyday.agriculture.tools.identify import AgriIdentifyTool
from engine.domains.everyday.agriculture.tools.parcels import AgriParcelsTool
from engine.domains.everyday.agriculture.tools.plant_net import AgriPlantNetTool
from engine.domains.everyday.agriculture.tools.records import AgriRecordsTool
from engine.domains.everyday.agriculture.tools.sentinel import AgriSentinelTool
from engine.domains.everyday.agriculture.tools.station import AgriStationTool
from engine.domains.everyday.agriculture.tools.weather import AgriWeatherTool


AGENT_TOOLS = (AgriComputeTool, AgriWeatherTool, AgriStationTool, AgriIdentifyTool, AgriPlantNetTool, AgriParcelsTool,
               AgriSentinelTool, AgriRecordsTool, AgriGardenTool)
