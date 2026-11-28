"""
Tools of the Chemistry domain agent (engine/domains/science/chemistry/agent.py). Every number is COMPUTED by
engine/domains/science/chemistry (numpy and the standard library in CarlEgid's own process, or the free programs the user installed:
RDKit in the agent's Python, Open Babel, OPSIN, OSRA, all sandboxed and offline), never by the model; results carry
their assumptions and, where a second independent way exists, a "check" that must agree.

  chem_compute         (read-only) stoichiometry, formulas, balancing, oxidation states, exact masses and isotope
                       patterns, pH and speciation, solubility, buffers, simulated titrations, end points, lab
                       statistics, calibration, uncertainty budgets, gases, thermochemistry, kinetics,
                       electrochemistry, colligative properties, Beer-Lambert, solution preparation, water analysis
  chem_analyze         (read-only) the user's files: calibration and titration tables, chromatograms, IR spectra (the
                       infrared analysis CarlEgid already had), peak lists, spectral and MS/MS library matching,
                       kinetics data
  chem_plot            (writes a PNG in the chat's outputs folder) titration curves, speciation diagrams, calibration
                       lines, chromatograms, spectra, any x-y series
  chem_molecule        (read-only) RDKit properties, functional groups, stereochemistry, substructure / similarity
                       search; OPSIN name -> structure; OSRA picture -> SMILES (to be confirmed by the user)
  chem_structure_file  (writes in the outputs folder) 2D drawings, format conversions (RDKit / Open Babel), property
                       tables of a molecule collection
  chem_pubchem         (read-only, online: PubChem, declared) properties, identifiers and GHS hazards of a compound
  chem_molar_mass      (main loop, keyword-only) molar mass and composition without delegating
"""

from __future__ import annotations

# Split by responsibility into: common, analyze, compute, molecule, plot, pub_chem, structure_file, catalog,
# molar_mass. Every name of the old module stays importable from here: its imports, then its definitions (re-
# exports).
# Each name is imported from its own module only when it is first read (engine/domains/framework/lazy_exports.py,
# I217 M2 g): loading one tool class loads that tool's module, not every tool of the agent.
from engine.domains.framework.lazy_exports import lazy_exports

__getattr__, __dir__ = lazy_exports(__name__, {
    "pathlib": ("Path",),
    "typing": ("Any", "Callable"),
    "engine.core.i18n": ("msg",),
    "engine.tools.framework.base": ("Tool", "ToolContext", "ToolResult"),
    "engine.domains.framework.compute_catalogue": ("CATALOGUE",),
    "engine.domains.framework.domain_tool": ("DomainTool", "to_json"),
    "engine.domains.framework.operation_specs": ("catalogue_answer", "function_catalogue"),
    "engine.domains.science.chemistry": ("tool_specs",),
    "engine.tools.framework.definition": ("ToolAnnotations",),
    "engine.domains.science.chemistry.tools.common": (
        "ERRORS", "MAX_RESULT_CHARS", "RESULT_NOTE", "_agent", "_call", "_existing", "_helper_failure", "_json",
        "_molecule_files", "_nested_paths", "_path", "_plain", "_require", "_result", "chemistry_settings",
    ),
    "engine.domains.science.chemistry.tools.analyze": ("ANALYZE_OPERATIONS", "ChemAnalyzeTool", "_analyze"),
    "engine.domains.science.chemistry.tools.compute": ("COMPUTE_OPERATIONS", "ChemComputeTool", "_operations"),
    "engine.domains.science.chemistry.tools.molecule": ("ChemMoleculeTool", "MOLECULE_OPERATIONS", "_missing"),
    "engine.domains.science.chemistry.tools.plot": ("ChemPlotTool", "PLOT_OPERATIONS", "_plot"),
    "engine.domains.science.chemistry.tools.pub_chem": ("ChemPubChemTool",),
    "engine.domains.science.chemistry.tools.structure_file": ("ChemStructureFileTool", "STRUCTURE_FILE_OPERATIONS"),
    "engine.domains.science.chemistry.tools.catalog": ("AGENT_TOOLS",),
    "engine.domains.science.chemistry.tools.molar_mass": ("ChemMolarMassTool",),
}, modules=("asyncio", "inspect", "numpy as np"))
