"""
Tools of the Biology domain agent (engine/domains/science/biology/agent.py). Each one computes its result with
engine/domains/science/biology (never made up by the model), writes NEW files only into the chat's outputs folder (a chart SVG and a
CSV table when the result has a curve; never overwriting, never touching the user's files) and, when a library /
program / data set is missing, returns the "not installed: ask the user" text with the command for this operating
system (engine/domains/framework/dependencies.py).

  bio_enzyme_kinetics   Michaelis-Menten / Hill fits, Lineweaver-Burk, inhibition models by AICc
  bio_growth            growth curve (mu_max, doubling time, lag, Gompertz), generation time, CFU from plates
  bio_antibiogram       MIC / zone categories with the user's EUCAST breakpoints, MIC of a dilution series
  bio_genetics          crosses, chi-square, Hardy-Weinberg (+ exact test), map distances, drift, selection
  bio_population_model  logistic, Lotka-Volterra, competition, SIR / SEIR, epidemiological measures
  bio_diversity         alpha / beta diversity from counts, tables or Darwin Core Archives
  bio_buffer            biological buffer recipes (Henderson-Hasselbalch, temperature-corrected pKa)
  bio_assay             standard curves (linear / 4PL) with unknowns, Western blot densitometry
  bio_flow_cytometry    FCS files: channels, sequential gates, compensation, export of a population (FCS 3.1)
  bio_sbml              SBML models: read, simulate, write a mass-action network
  bio_read_data         Sea-Bird CTD .cnv profiles, RDML qPCR files
  bio_taxonomy          NCBI Taxonomy offline; GBIF, Catalogue of Life, OBIS online (declared services)
  bio_microscopy        microscopy images: metadata, cell / nucleus counts, colony counts (agent's Python, offline)
  bio_ephys             electrophysiology ABF / NWB recordings (agent's Python, offline)
  bio_identify_species  birds from song (BirdNET), organisms from photos (BioCLIP): hypotheses with scores
"""

from __future__ import annotations

# Split by responsibility into: common, antibiogram, assay, buffer, data_file, diversity, ephys, flow, genetics,
# growth, identify, kinetics, microscopy, model, sbml, taxonomy. Every name of the old module stays importable from
# here: its imports, then its definitions (re-exports).
# Each name is imported from its own module only when it is first read (engine/domains/framework/lazy_exports.py,
# I217 M2 g): loading one tool class loads that tool's module, not every tool of the agent.
from engine.domains.framework.lazy_exports import lazy_exports

__getattr__, __dir__ = lazy_exports(__name__, {
    "pathlib": ("Path",),
    "engine.domains.framework": ("dependencies", "online"),
    "engine.domains.science.biology": ("BiologyError", "biology_settings", "data_folder", "tool_specs as specs"),
    "engine.domains.science.biology.numeric": ("Report",),
    "engine.core.i18n": ("msg",),
    "engine.storage.output_names": ("clean_stem", "free_file"),
    "engine.tools.framework.base": ("PATH_SCOPE_READ", "ToolContext", "ToolResult", "resolve_target", "truncate"),
    "engine.tools.framework.definition": ("ToolAnnotations",),
    "engine.domains.framework.domain_tool": ("DomainTool",),
    "engine.domains.science.biology.tools.common": (
        "_BioTool", "_PathTool", "_agent", "_free", "_helper_result", "_limit", "_numbers", "_stem", "deliver",
        "run_helper",
    ),
    "engine.domains.science.biology.tools.antibiogram": ("BioAntibiogramTool",),
    "engine.domains.science.biology.tools.assay": ("BioAssayTool",),
    "engine.domains.science.biology.tools.buffer": ("BioBufferTool",),
    "engine.domains.science.biology.tools.data_file": ("BioDataFileTool",),
    "engine.domains.science.biology.tools.diversity": ("BioDiversityTool",),
    "engine.domains.science.biology.tools.ephys": ("BioEphysTool",),
    "engine.domains.science.biology.tools.flow": ("BioFlowTool",),
    "engine.domains.science.biology.tools.genetics": ("BioGeneticsTool",),
    "engine.domains.science.biology.tools.growth": ("BioGrowthTool",),
    "engine.domains.science.biology.tools.identify": ("BioIdentifyTool",),
    "engine.domains.science.biology.tools.kinetics": ("BioKineticsTool",),
    "engine.domains.science.biology.tools.microscopy": ("BioMicroscopyTool", "HELPER_DEPENDENCIES"),
    "engine.domains.science.biology.tools.model": ("BioModelTool",),
    "engine.domains.science.biology.tools.sbml": ("BioSbmlTool",),
    "engine.domains.science.biology.tools.taxonomy": ("BioTaxonomyTool",),
}, modules=("asyncio", "csv", "re"))
