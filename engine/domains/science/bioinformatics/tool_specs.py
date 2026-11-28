"""
Input schemas and operation catalogues of the Bioinformatics tools (engine/domains/science/bioinformatics/tools/),
read by the strict argument check and by find_tools (engine/tools/framework/operations.py).

  bio_sequence, bio_cloning, bio_export, bio_analysis   the operations read the keys of `args` they know and ignore
                                                        the others: open schemas, written from the code
  bio_lab, bio_stats                                    call the engine function with **args (an unknown key fails):
                                                        closed schemas from the signatures (from_signature)
"""

from __future__ import annotations

from engine.domains.framework.operation_specs import LazyCatalogue, from_signature, obj
from engine.tools.framework.operations import OperationSpec, operations_input_schema

STRINGS = {"type": "array", "items": {"type": "string"}}
NUMBERS = {"type": "array", "items": {"type": "number"}}
GENETIC_CODES = [1, 2, 3, 4, 5, 6, 11]


def num(description: str, **extra) -> dict:
    return {"type": "number", "description": description, **extra}


def text(description: str, **extra) -> dict:
    return {"type": "string", "description": description, **extra}


def integer(description: str, **extra) -> dict:
    return {"type": "integer", "description": description, **extra}


def flag(description: str, default: bool) -> dict:
    return {"type": "boolean", "description": description, "default": default}


SEQUENCE_PROPERTIES = {
    "sequence": text("The sequence (letters; FASTA text accepted)"),
    "path": text("Or a sequence file: FASTA, GenBank, EMBL, SnapGene .dna, .ab1"),
    "record": text("Which record of a multi-record file (name or 1-based number; the first when absent)"),
    "circular": {"type": "boolean", "description": "Circular topology (plasmids); when absent: linear for sequence text, the file's own topology for a path"},
}
TABLE = {"table": integer("NCBI genetic code: 1-6 or 11 (others are refused; 0: 1)", default=1)}
USAGE = {"usage_table": text("Codon usage table as text ('CODON count' lines or Kazusa / GCG style)"),
         "reference_path": text("Or a FASTA of coding sequences of the host (the usage is counted from it)")}
USAGE_PATHS = ("reference_path",)     # read by the tools: the permission checks see it (call_paths.py)

# --------------------------------------------------------------------------- #
# bio_sequence
# --------------------------------------------------------------------------- #

SEQUENCE_SPECS = {
    "info": OperationSpec("Name, length, kind (DNA / RNA / protein), topology, GC", obj()),
    "reverse_complement": OperationSpec("Reverse complement (IUPAC codes kept)", obj()),
    "complement": OperationSpec("Complement", obj()),
    "transcribe": OperationSpec("DNA to RNA", obj()),
    "translate": OperationSpec("Protein of one reading frame", obj({
        **TABLE, "frame": integer("Reading frame 1-3, -1..-3 on the reverse strand (0: 1)", default=1),
        "to_stop": flag("Stop at the first stop codon", False)})),
    "orfs": OperationSpec("Open reading frames of the six frames, longest first", obj({
        **TABLE, "min_aa": integer("Shortest ORF, amino acids", default=30),
        "alternative_starts": flag("Also the code's alternative start codons", False),
        "max": integer("ORFs listed", default=20)})),
    "gc": OperationSpec("GC content", obj()),
    "composition": OperationSpec("Letter counts and fractions", obj()),
    "find_motif": OperationSpec("Positions of an IUPAC motif (1-based, forward coordinates)", obj({
        "motif": text("The motif (IUPAC letters)"), "both_strands": flag("Search the reverse strand too", True)},
        ("motif",))),
    "protein_properties": OperationSpec("Mass, pI, extinction coefficient, GRAVY (a nucleotide sequence is "
                                        "translated to the first stop first)", obj(TABLE)),
    "dna_mass": OperationSpec("Molecular mass, g/mol (5' monophosphate convention)", obj({
        "double_stranded": flag("Mass of the duplex", False)})),
    "tm": OperationSpec("Nearest-neighbour melting temperature (Wallace rule for comparison)", obj({
        "na_mm": num("Na+ concentration, mM", default=50), "primer_nm": num("Primer concentration, nM", default=25),
        "target_nm": num("Target concentration, nM (the primer's when absent)")})),
    "codon_usage": OperationSpec("Codon counts and frequencies", obj(TABLE)),
    "cai": OperationSpec("Codon Adaptation Index (Sharp & Li 1987) against a usage table", obj({**TABLE, **USAGE}),
                         path_arguments=USAGE_PATHS),
}
SEQUENCE_SCHEMA = operations_input_schema(SEQUENCE_SPECS, tool_name="bio_sequence", extra=SEQUENCE_PROPERTIES)

# --------------------------------------------------------------------------- #
# bio_cloning
# --------------------------------------------------------------------------- #

CUSTOM = {"type": "array", "description": "Enzymes not in the built-in table", "items": {"type": "object",
          "properties": {"name": text("Name"), "site": text("Recognition site, IUPAC letters"),
                         "top_cut": integer("Top-strand cut after this many bases of the site"),
                         "bottom_cut": integer("Bottom-strand cut, same reference (site length - top_cut when "
                                               "absent)")}, "required": ["site"]}}
FRAGMENTS = {"type": "array", "description": "Sequences in assembly order: text, {name, sequence} or {path} / a "
             "sequence file path", "items": {"type": ["string", "object"], "properties": {
                 "name": text("Name"), "sequence": text("Sequence"), "path": text("Sequence file")}}}
ANNEAL = {"circular": flag("Circular product", True)}
RULES = {
    "min_len": integer("Shortest primer, nt", default=18), "max_len": integer("Longest primer, nt", default=25),
    "opt_len": integer("Optimal primer length, nt", default=20), "min_gc": num("Lowest GC, %", default=40.0),
    "max_gc": num("Highest GC, %", default=60.0), "min_tm": num("Lowest Tm, °C", default=57.0),
    "max_tm": num("Highest Tm, °C", default=63.0), "opt_tm": num("Optimal Tm, °C", default=60.0),
    "max_tm_diff": num("Largest Tm difference of a pair, °C", default=3.0),
    "max_self_run": integer("Longest self-complementary run", default=4),
    "max_pair_run": integer("Longest complementary run between the primers", default=4),
    "product_min": integer("Shortest product, bp", default=100),
    "product_max": integer("Longest product, bp", default=1000),
    "na_mm": num("Na+ concentration, mM", default=50.0), "oligo_nm": num("Primer concentration, nM", default=250.0),
}

CLONING_SPECS = {
    "restriction_map": OperationSpec("Sites and cut positions of the chosen enzymes on the template", obj({
        "enzymes": {**STRINGS, "description": "Enzyme names of the built-in table (common six-cutters and Type IIS "
                                              "when absent)"}, "custom": CUSTOM})),
    "digest": OperationSpec("Fragments of a single or multiple digest, sorted by size", obj({
        "enzymes": {**STRINGS, "description": "Enzyme names of the built-in table"}, "custom": CUSTOM})),
    "pcr": OperationSpec("In-silico PCR: binding sites and products (5' tails included)", obj({
        "forward": text("Forward primer, 5'->3'"), "reverse": text("Reverse primer, 5'->3'"),
        "max_mismatches": integer("Mismatches allowed away from the 3' end", default=0),
        "anneal_length": integer("3' bases that must bind (0: the 3' 25 bases, or the whole primer when shorter)", default=0)},
        ("forward", "reverse"))),
    "design_primers": OperationSpec("Primer pairs around a target (primer3 when installed, else the built-in "
                                    "design; the result says which)", obj({
                                        "target_start": integer("First base of the target, 1-based"),
                                        "target_end": integer("Last base of the target, 1-based"),
                                        "pairs": integer("Pairs returned", default=5),
                                        "designer": text("builtin: the built-in design even when primer3 is installed (other values: ignored)"), **RULES})),
    "primer_check": OperationSpec("Tm, GC, 3' clamp, runs of each primer and complementarity between them", obj({
        "primers": {**STRINGS, "description": "Primer sequences, 5'->3'"}}, ("primers",))),
    "gibson": OperationSpec("Gibson / HiFi assembly primers, overlaps and the assembled sequence", obj({
        "fragments": FRAGMENTS, **ANNEAL, "overlap": integer("Overlap length, bp", default=30),
        "anneal_tm": num("Target Tm of the annealing parts, °C", default=60)}, ("fragments",))),
    "golden_gate": OperationSpec("Golden Gate primers, overhangs checked, internal sites to domesticate", obj({
        "parts": FRAGMENTS, "fragments": {**FRAGMENTS, "description": "Same as parts"},
        "enzyme": text("Type IIS enzyme (BsaI, BsmBI, Esp3I, BbsI, SapI, BspQI, PaqCI, AarI, BtgZI)",
                       default="BsaI"), **ANNEAL,
        "anneal_tm": num("Target Tm of the annealing parts, °C", default=58),
        "padding": text("5' padding bases before the site", default="GCGC")})),
    "codon_optimise": OperationSpec("Back-translation with a usage table, forbidden sites removed, CAI before / "
                                    "after", obj({
                                        "protein": text("Protein sequence"),
                                        "cds": text("Or a coding sequence (the sequence / path arguments work too)"),
                                        **USAGE, **TABLE,
                                        "strategy": text("Codon choice: weighted, else most_frequent",
                                                         default="most_frequent"),
                                        "avoid": {**STRINGS, "description": "Sites to keep out (IUPAC)"},
                                        "seed": integer("Seed of the weighted choice", default=1)}),
                                    path_arguments=USAGE_PATHS),
}
CLONING_SCHEMA = operations_input_schema(CLONING_SPECS, tool_name="bio_cloning", extra=SEQUENCE_PROPERTIES)

# --------------------------------------------------------------------------- #
# bio_lab, bio_stats (closed: the functions refuse unknown keyword arguments)
# --------------------------------------------------------------------------- #

QUANTITY = "quantity: a number or text with its unit, e.g. '10 mM', '50 ng/µL', '2 µL'"


def _lab_specs() -> dict[str, OperationSpec]:
    from engine.domains.science.bioinformatics import bench

    q = QUANTITY
    return {
        "dilution": from_signature(bench.dilution, "C1 x V1 = C2 x V2: give exactly three of c1, v1, c2, v2",
                                   {"c1": f"Stock concentration ({q})", "v1": f"Stock volume ({q})",
                                    "c2": f"Final concentration ({q})", "v2": f"Final volume ({q})",
                                    "mw": "Molar mass, g/mol (mixing mass and molar units)"}),
        "serial_dilution": from_signature(bench.serial_dilution, "Serial dilution series (1-48 steps)", {
            "start": f"Start concentration ({q})", "factor": "Dilution factor per step (> 1)",
            "steps": "Number of steps (1-48)", "final_volume": f"Volume of each tube ({q})"}),
        "solution": from_signature(bench.solution, "Mass to weigh (concentration given) or concentration obtained "
                                   "(mass given)", {"volume": f"Volume ({q})",
                                                    "concentration": f"Concentration to prepare ({q})",
                                                    "mass": f"Mass weighed ({q})", "mw": "Molar mass, g/mol",
                                                    "purity_percent": "Purity, %"}),
        "nucleic_acid": from_signature(bench.nucleic_acid, "Mass, moles and copies of DNA / RNA (NEB formulas)", {
            "length": "Length, bases or base pairs", "kind": "dsDNA, ssDNA or RNA",
            "mass": f"Mass ({q})", "moles": "Amount, e.g. '0.05 pmol'"}),
        "ligation": from_signature(bench.ligation, "Insert mass for a molar insert:vector ratio", {
            "vector_bp": "Vector length, bp", "insert_bp": "Insert length, bp", "vector_mass": f"Vector mass ({q})",
            "ratio": "Molar ratio insert:vector"}),
        "buffer": from_signature(bench.buffer, "Buffer recipe from stocks or solids", {
            "total_volume": f"Total volume ({q})",
            "components": "List of {name, final, stock} (liquid stock) or {name, final, mw} (solid, g/mol)"}),
        "ddct": from_signature(bench.ddct, "qPCR relative quantification (Livak; Pfaffl with efficiencies)", {
            "rows": "List of {sample, gene, ct} (replicates as repeated rows)", "reference_gene": "Reference gene",
            "control_sample": "Calibrator sample", "efficiencies": "{gene: amplification factor (2.0) or percent}"}),
        "plate_layout": OperationSpec(**_plate_layout(bench)),
    }


def _plate_layout(bench) -> dict:
    spec = from_signature(bench.plate_layout, "Well assignment of samples and controls (grid and CSV)", {
        "samples": "Sample names", "replicates": "Replicates of each", "controls": "Control names (placed first)",
        "by": "Fill order: row or column", "randomise": "Shuffle the wells", "seed": "Seed of the shuffle",
        "skip_edges": "Leave the edge wells empty"})
    args = dict(spec.args)
    args["properties"] = {**args["properties"], "plate": integer("Wells of the plate", enum=[6, 12, 24, 48, 96, 384],
                                                                 default=96)}
    return {"summary": spec.summary, "args": args}


def _stats_specs() -> dict[str, OperationSpec]:
    from engine.domains.science.bioinformatics import stats

    return {
        "p_adjust": from_signature(stats.p_adjust, "Multiple-testing correction (as R p.adjust)", {
            "p_values": "The p-values", "method": "bonferroni, holm, hochberg, BH (fdr) or BY"}),
        "kaplan_meier": from_signature(stats.kaplan_meier, "Kaplan-Meier curves, medians, log-rank test", {
            "times": "Follow-up times", "events": "1 = event, 0 = censored", "groups": "Group of each subject"}),
        "sample_size": from_signature(stats.sample_size, "Sample size for a power", {
            "design": "two_means, one_mean, paired or two_proportions", "effect_size": "Cohen's d",
            "delta": "Difference (with sd)", "sd": "Standard deviation", "p1": "Proportion 1", "p2": "Proportion 2",
            "ratio": "n2 / n1"}),
    }


LAB_SPECS = LazyCatalogue(_lab_specs, with_catalogue=False)
STATS_SPECS = LazyCatalogue(_stats_specs, with_catalogue=False)
LAB_OPERATIONS = ("dilution", "serial_dilution", "solution", "nucleic_acid", "ligation", "buffer", "ddct",
                  "plate_layout")
STATS_OPERATIONS = ("p_adjust", "kaplan_meier", "sample_size")


def args_schema(operations: tuple[str, ...], tool_name: str) -> dict:
    return {"type": "object", "properties": {
        "operation": {"type": "string", "enum": list(operations), "description": "What to compute"},
        "args": {"type": "object", "description": f"The operation's keyword arguments, no others (each operation's "
                                                  f"list: find_tools '{tool_name} <operation>')"}},
        "required": ["operation"]}


# --------------------------------------------------------------------------- #
# bio_export
# --------------------------------------------------------------------------- #

FILENAME = {"filename": text("File name without extension (a name per operation when absent; never overwrites)")}


def _export_specs() -> dict[str, OperationSpec]:
    from engine.domains.science.bioinformatics import bench

    plate = _plate_layout(bench)
    plate["args"] = {**plate["args"], "properties": {**plate["args"]["properties"], **FILENAME}}
    return {
        "fasta": OperationSpec("FASTA file of the records", obj({"records": {"type": "array", "items": {
            "type": "object", "properties": {"name": text("Record name"), "sequence": text("Sequence"),
                                             "description": text("Description")}, "required": ["sequence"]},
            "description": "The records"}, **FILENAME}, ("records",))),
        "genbank": OperationSpec("GenBank file of one annotated sequence", obj({
            "name": text("Record name", default="construct"), "sequence": text("Sequence"),
            "description": text("Definition line"), "circular": flag("Circular topology", False),
            "features": {"type": "array", "description": "Annotations (1-based, inclusive)", "items": {
                "type": "object", "properties": {
                    "type": text("Feature type", default="misc_feature"), "start": integer("First base"),
                    "end": integer("Last base"), "strand": {"type": ["string", "integer"],
                                                            "description": "'-' or -1 for the reverse strand"},
                    "label": text("Label")}, "required": ["start", "end"]}}, **FILENAME}, ("sequence",))),
        "csv": OperationSpec("CSV table", obj({"columns": {**STRINGS, "description": "Header row"},
                                               "rows": {"type": "array", "items": {"type": "array"},
                                                        "description": "Data rows"}, **FILENAME})),
        "plate_layout": OperationSpec("Plate layout as CSV (the bio_lab plate_layout arguments)", plate["args"]),
        "environment": OperationSpec("conda environment.yml (conda-forge + bioconda; no versions pinned)", obj({
            "name": text("Environment name", default="bioinfo-project"),
            "programs": {**STRINGS, "description": "Programs (bio_run names, e.g. samtools, blastn)"},
            "python": text("Python version", default="3.11"),
            "python_packages": {**STRINGS, "description": "Other conda packages"}, **FILENAME})),
        "workflow": OperationSpec("Workflow file: Snakefile or Nextflow main.nf", obj({
            "kind": text("Workflow system: snakemake, else nextflow", default="snakemake"),
            "text": text("The workflow text"), **FILENAME}, ("text",))),
    }


EXPORT_OPERATIONS = ("fasta", "genbank", "csv", "plate_layout", "environment", "workflow")
EXPORT_SPECS = LazyCatalogue(_export_specs, with_catalogue=False)

# --------------------------------------------------------------------------- #
# bio_analysis
# --------------------------------------------------------------------------- #

FIGURE = {"format": text("Picture format: png, svg or pdf (any other value: png)", default="png"), **FILENAME}
TABLE_FILE = text("CSV / TSV table (first column = row names)")

ANALYSIS_SPECS = {
    "pairwise_align": OperationSpec("Global (Needleman-Wunsch) or local (Smith-Waterman) alignment of two "
                                    "sequences", obj({
                                        "a": text("First sequence"), "b": text("Second sequence"),
                                        "mode": text("Alignment mode: local, else global", default="global"),
                                        "kind": text("'protein' forces protein scoring (any other value: detected "
                                                     "from the letters)"),
                                        "matrix": text("Protein substitution matrix", default="BLOSUM62"),
                                        "match": num("Nucleotide match score", default=2),
                                        "mismatch": num("Nucleotide mismatch score", default=-3),
                                        "gap_open": num("Gap open score (-10 protein, -5 nucleotide when absent)"),
                                        "gap_extend": num("Gap extend score (-0.5 protein, -2 nucleotide when "
                                                          "absent)"),
                                        "save": flag("Also write the alignment as a text file", False), **FILENAME},
                                    ("a", "b"))),
    "msa_convert": OperationSpec("Alignment file to another format (Biopython AlignIO)", obj({
        "path": text("Alignment file"), "from": text("Its format (clustal, stockholm, phylip, nexus, fasta...)"),
        "to": text("Target format", default="fasta"),
        "molecule_type": text("Molecule type written to Nexus", default="DNA"), **FILENAME}, ("path", "from"))),
    "tree": OperationSpec("Distance tree (NJ / UPGMA) from an alignment: Newick + PNG picture", obj({
        "path": text("Alignment file"), "format": text("Alignment format (AlignIO name)", default="fasta"),
        "method": text("Tree method: upgma, else nj", default="nj"),
        "model": text("Distance model (Biopython DistanceCalculator)", default="identity"),
        "outgroup": text("Leaf to root the tree on"), "title": text("Picture title"), **FILENAME}, ("path",))),
    "tree_draw": OperationSpec("Newick tree drawn as a picture", obj({
        "path": text("Newick file"), "title": text("Picture title"), **FIGURE}, ("path",))),
    "plasmid_map": OperationSpec("Circular map of a GenBank / EMBL / SnapGene file", obj({
        "path": text("Sequence file (.gb / .embl / .dna)"), **FIGURE}, ("path",))),
    "deseq2": OperationSpec("Bulk RNA-seq differential expression (pyDESeq2; RAW integer counts): results CSV and "
                            "volcano plot", obj({
                                "counts": TABLE_FILE, "metadata": text("Sample table (first column = sample names)"),
                                "factor": text("Metadata column of the design", default="condition"),
                                "contrast": {**STRINGS, "description": "[factor, test level, reference level]"},
                                "alpha": num("Adjusted p-value cut-off", default=0.05),
                                "lfc_threshold": num("|log2 fold change| marked in the plot", default=1.0),
                                "min_total_count": integer("Genes with fewer total counts are dropped", default=10),
                                "top": integer("Significant genes listed", default=20),
                                "genes_in_rows": flag("Counts with genes in rows (orientation checked)", True),
                                **FIGURE}, ("counts", "metadata"))),
    "volcano": OperationSpec("Volcano plot of a results table", obj({
        "path": TABLE_FILE, "lfc_column": text("Fold-change column", default="log2FoldChange"),
        "padj_column": text("Adjusted p-value column", default="padj"),
        "alpha": num("Adjusted p-value cut-off", default=0.05),
        "lfc_threshold": num("|log2 fold change| cut-off", default=1.0), **FIGURE}, ("path",))),
    "heatmap": OperationSpec("Heatmap of the numeric columns of a table", obj({
        "path": TABLE_FILE, "top": integer("Only the most variable rows"),
        "zscore": flag("Row z-scores", True), **FIGURE}, ("path",))),
    "enrichment": OperationSpec("Over-representation (gene list) or preranked GSEA (ranked table) on LOCAL .gmt "
                                "gene sets, offline", obj({
                                    "gene_sets": {**STRINGS, "description": "Local .gmt files"},
                                    "genes": {**STRINGS, "description": "Gene list (over-representation)"},
                                    "ranked": text("Two-column table gene, score (preranked GSEA)"),
                                    "background": {"description": "Background for over-representation (gseapy "
                                                                  "enrich: gene list, file or number)"},
                                    "permutations": integer("GSEA permutations", default=1000),
                                    "min_size": integer("Smallest gene set", default=15),
                                    "max_size": integer("Largest gene set", default=500), **FILENAME},
                                ("gene_sets",))),
    "singlecell": OperationSpec("scanpy: QC, normalisation, HVG, PCA, neighbours, Leiden, UMAP, markers; new .h5ad "
                                "and plots", obj({
                                    "path": text(".h5ad file, 10x .h5 file or 10x matrix folder"),
                                    "min_genes": integer("Genes per cell, minimum", default=200),
                                    "min_cells": integer("Cells per gene, minimum", default=3),
                                    "max_mito_percent": num("Highest mitochondrial %", default=20),
                                    "mito_prefix": text("Mitochondrial gene prefix (MT- or mt- detected when "
                                                        "absent)"),
                                    "n_top_genes": integer("Highly variable genes", default=2000),
                                    "n_neighbors": integer("Neighbours of the graph", default=15),
                                    "resolution": num("Clustering resolution", default=1.0), **FILENAME},
                                ("path",))),
    "structure_compare": OperationSpec("Superposition of two structures on their CA atoms (biotite): RMSD", obj({
        "path_a": text("Fixed structure (PDB / mmCIF)"), "path_b": text("Mobile structure"),
        "chain_a": text("Chain of a"), "chain_b": text("Chain of b")}, ("path_a", "path_b"))),
    "survival_plot": OperationSpec("Kaplan-Meier curves (computed by bio_stats' code) drawn, log-rank p in the "
                                   "title", obj({
                                       "times": {**NUMBERS, "description": "Follow-up times"},
                                       "events": {"type": "array", "items": {"type": "integer"},
                                                  "description": "1 = event, 0 = censored"},
                                       "groups": {**STRINGS, "description": "Group of each subject"},
                                       "time_label": text("x axis label", default="time"), **FIGURE})),
}
ANALYSIS_SCHEMA = operations_input_schema(ANALYSIS_SPECS, tool_name="bio_analysis", extra={
    "seed": integer("Seed of every random step (reported)", default=0)})

# --------------------------------------------------------------------------- #
# bio_read, bio_run, bio_quick
# --------------------------------------------------------------------------- #

READ_SCHEMA = {"type": "object", "properties": {
    "path": text("The file: GenBank / EMBL / SnapGene / .ab1 / FASTA, an alignment, or a Newick tree"),
    "kind": text("What the file is (auto: tree by Newick content, alignment by suffix .aln .sto .phy .nex .afa "
                 ".mfa, else sequences; any other value: sequences)", default="auto"),
    "include_sequence": flag("Also return the sequence letters (records up to 20,000 letters)", False)},
    "required": ["path"]}


def run_schema() -> dict:
    from engine.domains.science.bioinformatics.jobs import PROGRAMS

    return {"type": "object", "properties": {
        "program": text("The program", enum=list(PROGRAMS)),
        "args": {**STRINGS, "description": "Its arguments, one per item (no shell syntax)"},
        "inputs": {**STRINGS, "description": "Every file / folder the program reads (made readable; must exist)"},
        "label": text("Short label of the job folder (the program name when absent)")},
        "required": ["program", "args"]}


QUICK_OPERATIONS = ("reverse_complement", "translate", "gc", "tm", "protein_properties")
QUICK_SCHEMA = {"type": "object", "properties": {
    "operation": {"type": "string", "enum": list(QUICK_OPERATIONS), "description": "What to compute"},
    "sequence": text("The sequence (letters; FASTA text accepted)")}, "required": ["operation", "sequence"]}
