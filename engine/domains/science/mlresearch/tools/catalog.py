"""The lists of the tools (registration)."""

from __future__ import annotations




from engine.domains.science.mlresearch.tools.arch import MlArchTool
from engine.domains.science.mlresearch.tools.budget import MlBudgetTool
from engine.domains.science.mlresearch.tools.data import MlDataTool
from engine.domains.science.mlresearch.tools.finetune import FinetuneReadTool, FinetuneRunTool
from engine.domains.science.mlresearch.tools.free_vram import MlFreeVramTool
from engine.domains.science.mlresearch.tools.hub import MlHubTool
from engine.domains.science.mlresearch.tools.inspect import MlInspectTool
from engine.domains.science.mlresearch.tools.log import MlLogTool
from engine.domains.science.mlresearch.tools.profile import MlProfileTool
from engine.domains.science.mlresearch.tools.runs import MlRunsTool
from engine.domains.science.mlresearch.tools.stats import MlStatsTool
from engine.domains.science.mlresearch.tools.train import MlTrainTool


AGENT_TOOLS = (MlStatsTool, MlArchTool, MlBudgetTool, MlFreeVramTool, MlInspectTool, MlDataTool, MlRunsTool,
               MlLogTool, MlTrainTool, FinetuneReadTool, FinetuneRunTool, MlProfileTool, MlHubTool)
