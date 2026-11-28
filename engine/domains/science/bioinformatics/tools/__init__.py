"""
Tools of the Bioinformatics domain agent (engine/domains/science/bioinformatics/agent.py). Every number is COMPUTED by
engine/domains/science/bioinformatics (pure Python in the engine), by the libraries of the agent's Python (sandboxed helper) or by
the bioinformatics programs (sandboxed jobs), never by the model; each result states its method.

  bio_sequence   (read-only) sequence operations: reverse complement, translation, ORFs, GC, motifs, protein
                 properties, DNA mass, melting temperature, codon usage, CAI
  bio_read       (read-only) GenBank / EMBL / SnapGene / Sanger .ab1 / FASTA records and features, alignments
                 (Clustal, Stockholm, PHYLIP, Nexus, aligned FASTA) with their statistics, Newick trees
  bio_cloning    (read-only) restriction maps, digests, in-silico PCR, primer design (primer3 when installed, else
                 the built-in design), primer checks, Gibson and Golden Gate planning, codon optimisation
  bio_lab        (read-only) bench calculations: dilutions, solutions, DNA moles, ligation, buffers, qPCR ddCt,
                 growth curves, plate layouts
  bio_stats      (read-only) multiple-testing correction, Kaplan-Meier + log-rank, sample size
  bio_export     (writes NEW files in the chat's outputs folder) FASTA, GenBank, CSV, plate layouts, a conda
                 environment file, workflow files (Snakefile / Nextflow)
  bio_analysis   (writes NEW files) the library analyses: alignments, trees, plasmid maps, DESeq2, volcano,
                 heatmaps, enrichment on local gene sets, single-cell, structure superposition, survival plots
  bio_run        (runs a program) BLAST+, MAFFT, HMMER, FastQC, fastp, bwa, minimap2, samtools, bcftools, salmon,
                 IQ-TREE, SnpEff, Kraken2, Snakemake... sandboxed, network off, disk checked first, provenance
  bio_quick      (main loop, keyword-only) reverse complement, translation, GC, Tm and protein mass / pI of a
                 short sequence without delegating
"""

from __future__ import annotations

# Split by responsibility into: common, analysis, sequence, cloning, export, lab, quick, read, run, stats. Every
# name of the old module stays importable from here: its imports, then its definitions (re-exports).
# Each name is imported from its own module only when it is first read (engine/domains/framework/lazy_exports.py,
# I217 M2 g): loading one tool class loads that tool's module, not every tool of the agent.
from engine.domains.framework.lazy_exports import lazy_exports

__getattr__, __dir__ = lazy_exports(__name__, {
    "pathlib": ("Path",),
    "engine.core.i18n": ("msg",),
    "engine.storage.output_names": ("clean_stem", "free_file"),
    "engine.tools.framework.base": (
        "PATH_SCOPE_READ", "ToolContext", "ToolResult", "path_list", "resolve_target", "truncate",
    ),
    "engine.domains.framework.domain_tool": ("DomainTool",),
    "engine.domains.science.bioinformatics": ("tool_specs as specs",),
    "engine.tools.framework.definition": ("ToolAnnotations",),
    "engine.domains.science.bioinformatics.tools.common": (
        "NEW_FILES", "OFFLINE", "RESULT_NOTE", "_BioTool", "_agent", "_answer", "_args", "_max_chars", "_require",
        "looks_like_path", "nested_paths",
    ),
    "engine.domains.science.bioinformatics.tools.analysis": ("BioAnalysisTool",),
    "engine.domains.science.bioinformatics.tools.sequence": ("BioSequenceTool",),
    "engine.domains.science.bioinformatics.tools.cloning": ("BioCloningTool", "_primer3"),
    "engine.domains.science.bioinformatics.tools.export": ("BioExportTool", "_free"),
    "engine.domains.science.bioinformatics.tools.lab": ("BioLabTool",),
    "engine.domains.science.bioinformatics.tools.quick": ("BioQuickTool",),
    "engine.domains.science.bioinformatics.tools.read": ("BioReadTool",),
    "engine.domains.science.bioinformatics.tools.run": ("BioRunTool", "_boltz_configured"),
    "engine.domains.science.bioinformatics.tools.stats": ("BioStatsTool",),
}, modules=("asyncio", "csv", "io", "json", "re", "shutil", "tempfile"))
