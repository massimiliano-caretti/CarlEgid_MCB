"""
Tools of the social-science agent "analyst" (engine/domains/humanities/social_science/agent.py). Every number is computed by
engine/domains/humanities/social_science (NumPy / exact tests), by R (rainette, FactoMineR, the user's R) or by PSPP, never by the model.
Each tool belongs to a MODULE (engine/domains/humanities/social_science/modules): a module turned off in socialscience.modules_disabled
refuses its tools.

  core        social_modules         the modules, what each mirrors (transparent / partial) and what is installed
              social_read_data       variables of a table (SPSS / Stata / SAS / R / Excel / ODS / CSV): labels, value
                                     labels, missing values, frequencies, means
              social_describe_groups catdes-style description of groups (v-tests, chi-square, Cramér's V)
              social_export          a table for SPAD (CSV + dictionary), CSV, SPSS .sav / .zsav / .por, Stata .dta
              social_sentiment       sentiment of texts: Sentix lexicon + rules (code) and the local model's
                                     annotations, their agreement with human labels (accuracy, F1, Cohen's kappa)
  iramuteq    social_corpus          builds / cleans / anonymises an IRaMuTeQ corpus (outputs folder)
              social_text_analysis   corpus check, lexicon, specificities, concordance, repeated segments
              social_reinert         Reinert classification with rainette (R), stability by double classification
              social_iramuteq_results  an IRaMuTeQ result folder summarised
  spad        social_factor_analysis CA / MCA / PCA + Ward classes + their description; NumPy and / or FactoMineR
  spss        social_spss            SPSS syntax written, run with PSPP, errors located, .spv / output read
  statistics  social_run_r           the user's / model's R (lavaan, pwr, jmv...) with a fixed seed, sandboxed
              social_stats_file      jamovi .omv, JASP .jasp, LimeSurvey .lss read
  qualitative social_coding_project  REFI-QDA .qdpx, QualCoder, Taguette: codes, usage, segments, memos
  elan        social_elan            ELAN .eaf read, written from a transcript, turned into a corpus
  networks    social_network         GEXF / GraphML / Pajek: metrics, conversions

Reads never change a source; writes go to the chat's outputs folder under new names (nothing is overwritten).
"""

from __future__ import annotations

# Split by responsibility into: common, describe_groups, export, modules, read_data, catalog, coding_project,
# corpus, elan, factor_analysis, iramuteq_results, network, reinert, run_r, spss, stats_file, text_analysis. Every
# name of the old module stays importable from here: its imports, then its definitions (re-exports).
# Each name is imported from its own module only when it is first read (engine/domains/framework/lazy_exports.py,
# I217 M2 g): loading one tool class loads that tool's module, not every tool of the agent.
from engine.domains.framework.lazy_exports import lazy_exports

__getattr__, __dir__ = lazy_exports(__name__, {
    "collections": ("Counter",),
    "pathlib": ("Path",),
    "engine.core.platform.os_support": ("write_private_text",),
    "engine.tools.framework.base": ("Tool", "ToolContext", "ToolResult", "truncate"),
    "engine.domains.humanities.social_science.tools.common": (
        "CORPUS_SOURCE", "MAX_INLINE_CHARS", "MAX_RESULT_CHARS", "_SocialTool", "_agent", "_corpus_source",
        "_existing", "_json", "_names", "_outputs", "_path", "_read_text", "_require", "module_refusal",
    ),
    "engine.domains.humanities.social_science.tools.describe_groups": ("SocialDescribeGroupsTool",),
    "engine.domains.humanities.social_science.tools.export": ("SocialExportTool",),
    "engine.domains.humanities.social_science.tools.modules": ("SocialModulesTool",),
    "engine.domains.humanities.social_science.tools.read_data": ("SocialReadDataTool", "variable_summary"),
    "engine.domains.humanities.social_science.tools.catalog": ("CORE_TOOLS",),
    "engine.domains.humanities.social_science.tools.coding_project": ("SocialCodingProjectTool",),
    "engine.domains.humanities.social_science.tools.corpus": ("SocialCorpusTool", "_document_text"),
    "engine.domains.humanities.social_science.tools.elan": ("SocialElanTool",),
    "engine.domains.humanities.social_science.tools.factor_analysis": ("SocialFactorAnalysisTool", "_top_points"),
    "engine.domains.humanities.social_science.tools.iramuteq_results": ("SocialIramuteqResultsTool",),
    "engine.domains.humanities.social_science.tools.network": ("SocialNetworkTool",),
    "engine.domains.humanities.social_science.tools.reinert": ("SocialReinertTool", "typical_segments"),
    "engine.domains.humanities.social_science.tools.run_r": ("SocialRunRTool",),
    "engine.domains.humanities.social_science.tools.spss": ("SocialSpssTool", "_csv_variables"),
    "engine.domains.humanities.social_science.tools.stats_file": ("SocialStatsFileTool",),
    "engine.domains.humanities.social_science.tools.sentiment": ("SocialSentimentTool",),
    "engine.domains.humanities.social_science.tools.text_analysis": ("SocialTextAnalysisTool",),
}, modules=("json", "math"))
