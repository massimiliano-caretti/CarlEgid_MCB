"""The lists of the tools (registration)."""

from __future__ import annotations



from engine.domains.arts.writing.tools.continuity import WritingContinuityTool
from engine.domains.arts.writing.tools.convert import WritingConvertTool
from engine.domains.arts.writing.tools.epub import WritingEpubTool
from engine.domains.arts.writing.tools.headlines import WritingHeadlinesTool
from engine.domains.arts.writing.tools.manuscript import WritingManuscriptTool
from engine.domains.arts.writing.tools.metre import WritingMetreTool
from engine.domains.arts.writing.tools.news_export import WritingNewsExportTool
from engine.domains.arts.writing.tools.onix import WritingOnixTool
from engine.domains.arts.writing.tools.print import WritingPrintTool
from engine.domains.arts.writing.tools.proofread import WritingProofreadTool
from engine.domains.arts.writing.tools.readability import WritingReadabilityTool
from engine.domains.arts.writing.tools.stats import WritingStatsTool
from engine.domains.arts.writing.tools.transcript import WritingTranscriptTool
from engine.domains.arts.writing.tools.word_press import WritingWordPressTool


AGENT_TOOLS = (WritingReadabilityTool, WritingStatsTool, WritingManuscriptTool, WritingContinuityTool,
               WritingProofreadTool, WritingHeadlinesTool, WritingTranscriptTool, WritingConvertTool, WritingEpubTool,
               WritingNewsExportTool, WritingOnixTool, WritingWordPressTool, WritingMetreTool, WritingPrintTool)
