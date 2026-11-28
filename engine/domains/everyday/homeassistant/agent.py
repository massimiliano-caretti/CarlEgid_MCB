"""
The Home Assistant domain agent: the user's own Home Assistant server through its local REST + WebSocket API
(engine/domains/everyday/homeassistant). Offered only in the turns that talk about the home (unrelated turns byte-identical); owner
only, unless the owner opens it to some network users with their areas / entities (Settings > Integrations > Home
Assistant). The simple read "is the front door locked?" stays in the main loop (ha_state, keyword-only).
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import ENGINE, PROGRAM, Dependency
from engine.domains.everyday.cameras.modules import register_module
from engine.domains.everyday.homeassistant import cameras, config
from engine.domains.everyday.homeassistant.access import LOCAL_SERVICE, REMOTE_SERVICE
from engine.domains.everyday.homeassistant.esphome import ESPHOME_SOURCES
from engine.domains.everyday.homeassistant.tools import AGENT_TOOLS, HAStateTool  # noqa: F401  (main_tools: the .md)

PIP = "pip install {} (in CarlEgid's environment)"

AGENT = load_agent(
    Path(__file__).with_name("homeassistant.md"),
    agent_tools=AGENT_TOOLS,
    dependencies=(
        Dependency("httpx", "httpx", ENGINE, "httpx", "Home Assistant's REST API", "BSD-3-Clause",
                   {"any": PIP.format("httpx")}, url="https://www.python-httpx.org", optional=False),
        Dependency("websockets", "websockets", ENGINE, "websockets", "Home Assistant's WebSocket API (areas, "
                   "statistics, energy, backups, Supervisor)", "BSD-3-Clause", {"any": PIP.format("websockets")},
                   url="https://websockets.readthedocs.io"),
        Dependency("pyyaml", "PyYAML", ENGINE, "yaml", "Home Assistant YAML (automations, scripts, dashboards)", "MIT",
                   {"any": PIP.format("pyyaml")}, url="https://pyyaml.org"),
        Dependency("pillow", "Pillow", ENGINE, "PIL", "charts of history, statistics and energy", "MIT-CMU (HPND)",
                   {"any": PIP.format("pillow")}, url="https://python-pillow.org"),
        Dependency("esphome", "ESPHome", PROGRAM, "esphome", "validates ESPHome YAML (`esphome config`)",
                   "MIT (Python) / GPL-3.0 (firmware)",
                   {"linux": "pipx install esphome", "windows": "pipx install esphome",
                    "macos": "brew install esphome"}, url="https://esphome.io/guides/installing_esphome"),
    ),
    online=(LOCAL_SERVICE, REMOTE_SERVICE, ESPHOME_SOURCES),
    network_access=config.network_access,
)

register_module(cameras.MODULE)     # its cameras in the Cameras agent's registry (camera_list, camera_snapshot)
