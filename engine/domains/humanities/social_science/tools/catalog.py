"""The lists of the tools (registration)."""

from __future__ import annotations



from engine.domains.humanities.social_science.tools.describe_groups import SocialDescribeGroupsTool
from engine.domains.humanities.social_science.tools.export import SocialExportTool
from engine.domains.humanities.social_science.tools.modules import SocialModulesTool
from engine.domains.humanities.social_science.tools.read_data import SocialReadDataTool
from engine.domains.humanities.social_science.tools.sentiment import SocialSentimentTool


CORE_TOOLS = (SocialModulesTool, SocialReadDataTool, SocialDescribeGroupsTool, SocialExportTool, SocialSentimentTool)
