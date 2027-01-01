"""
Tools of the "writing" domain agent (engine/domains/arts/writing/agent.py): every number and check is computed by
engine/domains/arts/writing, never written by the model.

  writing_readability   GULPEASE / Flesch / Flesch-Kincaid / LIX of a text or a file (also a keyword-only main-loop
                        tool: "indice Gulpease di questo testo" needs no delegation)
  writing_stats         word counts per chapter, cartelle, pages, reading time, repetitions, writing goals
  writing_manuscript    the outline of a Scrivener / Manuskript / novelWriter project or a document (chapters, words,
                        characters), and one chapter's text
  writing_continuity    names, ages, looks, dates and timeline across the chapters, with the issues found
  writing_proofread     own style rules + LanguageTool (grammar) and Hunspell (spelling) when installed
  writing_headlines     headline variants measured side by side
  writing_transcript    an interview transcript edited into Q&A / a script (outputs folder)
  writing_convert       Pandoc / LibreOffice / Calibre conversions (outputs folder)
  writing_epub          an EPUB 3 from a manuscript, checked (structure + epubcheck when installed)
  writing_news_export   NITF / NewsML-G2 files of a news story
  writing_onix          ONIX 3.0 record of a book (ISBN check digit verified)
  writing_wordpress     a post on the user's WordPress site: ALWAYS confirmed, online consent, draft by default
  writing_metre         metre, rhymes and closed forms of a poem (the Music agent's lyrics engine)
  writing_print         print-ready paperbacks: PDF check (trim, bleed, fonts, pages), interior LaTeX, cover size

Reads never change the source; writes go to the chat's outputs folder with a name that replaces nothing.
"""

from __future__ import annotations

# Split by responsibility into: common, continuity, convert, epub, headlines, manuscript, metre, news_export, onix,
# print, proofread, readability, stats, transcript, word_press, catalog. Every name of the old module stays
# importable from here: its imports, then its definitions (re-exports).
# Each name is imported from its own module only when it is first read (engine/domains/framework/lazy_exports.py,
# I217 M2 g): loading one tool class loads that tool's module, not every tool of the agent.
from engine.domains.framework.lazy_exports import lazy_exports

__getattr__, __dir__ = lazy_exports(__name__, {
    "datetime": ("date",),
    "pathlib": ("Path",),
    "engine.tools.framework.base": ("ToolContext", "ToolResult", "truncate"),
    "engine.tools.framework.definition": ("ToolAnnotations",),
    "engine.domains.arts.writing": ("tool_schemas as schemas",),
    "engine.domains.framework.domain_tool": ("DomainTool", "to_json"),
    "engine.storage": ("output_names",),
    "engine.domains.arts.writing.tools.common": (
        "MAX_INLINE_CHARS", "MAX_RESULT_CHARS", "_ReadTool", "_agent", "_json", "_manuscript", "_outputs", "_path",
        "_require", "writing_settings",
    ),
    "engine.domains.arts.writing.tools.continuity": ("WritingContinuityTool",),
    "engine.domains.arts.writing.tools.convert": ("WritingConvertTool",),
    "engine.domains.arts.writing.tools.epub": ("WritingEpubTool", "epubcheck_report", "find_epubcheck"),
    "engine.domains.arts.writing.tools.headlines": ("WritingHeadlinesTool",),
    "engine.domains.arts.writing.tools.manuscript": ("WritingManuscriptTool",),
    "engine.domains.arts.writing.tools.metre": ("WritingMetreTool",),
    "engine.domains.arts.writing.tools.news_export": ("WritingNewsExportTool",),
    "engine.domains.arts.writing.tools.onix": ("WritingOnixTool",),
    "engine.domains.arts.writing.tools.print": ("WritingPrintTool",),
    "engine.domains.arts.writing.tools.proofread": ("WritingProofreadTool",),
    "engine.domains.arts.writing.tools.readability": ("WritingReadabilityTool",),
    "engine.domains.arts.writing.tools.stats": ("WritingStatsTool",),
    "engine.domains.arts.writing.tools.transcript": ("WritingTranscriptTool",),
    "engine.domains.arts.writing.tools.word_press": ("WritingWordPressTool", "_agent_service"),
    "engine.domains.arts.writing.tools.catalog": ("AGENT_TOOLS",),
}, modules=("asyncio", "json", "re", "tempfile"))
