"""The lists of the tools (registration)."""

from __future__ import annotations



from engine.domains.everyday.homeassistant.tools.backup import HABackupTool
from engine.domains.everyday.homeassistant.tools.config import HAConfigTool
from engine.domains.everyday.homeassistant.tools.config_write import HAConfigWriteTool
from engine.domains.everyday.homeassistant.tools.control import HAControlTool
from engine.domains.everyday.homeassistant.tools.dashboard import HADashboardTool
from engine.domains.everyday.homeassistant.tools.e_s_p_home_check import HAESPHomeCheckTool
from engine.domains.everyday.homeassistant.tools.files import HAFilesTool
from engine.domains.everyday.homeassistant.tools.history import HAHistoryTool
from engine.domains.everyday.homeassistant.tools.overview import HAOverviewTool
from engine.domains.everyday.homeassistant.tools.system import HASystemTool
from engine.domains.everyday.homeassistant.tools.template import HATemplateTool
from engine.domains.everyday.homeassistant.tools.troubleshoot import HATroubleshootTool


AGENT_TOOLS = (HAOverviewTool, HAControlTool, HAHistoryTool, HAConfigTool, HAConfigWriteTool, HATroubleshootTool,
               HATemplateTool, HASystemTool, HABackupTool, HADashboardTool, HAFilesTool, HAESPHomeCheckTool)
