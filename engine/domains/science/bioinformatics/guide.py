"""
The bioinformatics method guide of the MAIN loop (the "bioinformatics" domain playbook of
engine/domains/framework/playbooks.py, given to the model in a bioinformatics turn that it answers itself) and the
bioinformatics part of the checks on that turn's scripts (engine/domains/framework/checks.py). Kept here, with the rest
of the field, as plain data: domain_playbooks.py builds its Playbook from it, so the text the model reads is the same.

The Bioinformatics agent has its own, longer method (the body of engine/domains/science/bioinformatics/bioinformatics.md).
"""

from __future__ import annotations

import re

# Keywords of a bioinformatics turn (case-insensitive) and the acronyms matched case-sensitively
TRIGGERS = (r"\bsingle[- ]cell\b", r"\bscRNA", r"\bRNA[- ]?seq", r"\bscanpy\b", r"\banndata\b", r"\bh5ad\b",
            r"\bfastq\b", r"\bfasta\b", r"\bDESeq2?\b", r"\bpydeseq2\b", r"\bgseapy\b",
            r"differential(ly)? express", r"espressione differenziale", r"differenzialmente espress",
            r"expresi[oó]n diferencial", r"expression diff[eé]rentielle", r"differentielle expression",
            r"\bgene set enrichment\b", r"\bGSEA\b", r"arricchimento (funzionale|di geni|dei geni|genico)",
            r"\btranscriptom", r"\btrascrittom", r"\btranscriptóm", r"\bgenom(a|as|e|es|i)?\b", r"\bgénome",
            r"\bvariant calling\b", r"\bvarianti genetiche\b", r"\bbcftools\b", r"\bsamtools\b",
            r"\bminimap2\b", r"\bblastn\b", r"\bblastp\b", r"\bMAFFT\b",
            r"sequence alignment", r"allineament\w* (di|delle|multiplo di) sequenz", r"alineamiento de secuencias",
            r"\bphylogen", r"\bfilogen", r"\bphylogén", r"\bfilogenia\b", r"\bbiopython\b", r"\bbioinformati")
EXACT = r"\b(BAM|VCF|CRAM|SAM file|BCF|BLAST\+?)(?=\W|$)"
EXTENSIONS = (".fasta", ".fa", ".fna", ".faa", ".ffn", ".fastq", ".fq", ".bam", ".sam", ".cram", ".vcf", ".bcf",
              ".h5ad", ".loom", ".gff", ".gff3", ".gtf")
# (text, needs, fallback): a step is shown when every "py:module" / "bin:program" it needs is available
STEPS = (
    ("Single-cell (scanpy + AnnData): QC first (sc.pp.calculate_qc_metrics: genes/cell, counts, % mito with "
     "var['mt']), filter with thresholds you state; then normalize_total + log1p, highly_variable_genes, "
     "scale (optional), pca, neighbors, leiden (random_state fixed), umap; markers with "
     "rank_genes_groups (report the adjusted p-values).", ("py:scanpy",),
     "Single-cell: QC (genes/cell, counts, % mito) -> normalisation + log -> variable genes -> PCA -> "
     "neighbour graph -> clustering -> markers with adjusted p-values."),
    ("Leiden clustering needs leidenalg: state the resolution used.", ("py:leidenalg",), ""),
    ("Bulk RNA-seq: RAW integer counts only (never TPM/FPKM) into pydeseq2 (DeseqDataSet + DeseqStats) with "
     "the design stated; filter low counts; use padj (Benjamini-Hochberg), never the raw p-values, for "
     "the gene list.", ("py:pydeseq2",),
     "Bulk RNA-seq: raw counts -> negative-binomial test -> Benjamini-Hochberg adjusted p-values -> "
     "enrichment; never the raw p-values for the gene list."),
    ("Enrichment with gseapy (prerank on the test statistic, or enrichr on the significant genes); name "
     "the gene-set library and its version.", ("py:gseapy",), ""),
    ("Variants: bcftools view/query/stats/norm for VCF/BCF (keep the header; state the filters: QUAL, DP, "
     "PASS).", ("bin:bcftools",),
     "Variants: keep the VCF header and state the filters (QUAL, DP, PASS)."),
    ("pysam for scripted access to BAM/CRAM/VCF (indexed fetch of a region).", ("py:pysam",), ""),
    ("Alignment: minimap2 (-ax sr / map-ont / asm5) | samtools sort, index, flagstat, depth; report the "
     "mapping rate.", ("bin:minimap2", "bin:samtools"), ""),
    ("Reads: fastp for trimming/QC, seqkit stats for counts and lengths.", ("bin:fastp", "bin:seqkit"), ""),
    ("Similarity search: BLAST+ (blastn/blastp; makeblastdb for a local database; outfmt 6 with evalue and "
     "pident).", ("bin:blastn",), ""),
    ("Multiple alignment with MAFFT (--auto), then a tree with Bio.Phylo (DistanceTreeConstructor; state "
     "the model and the outgroup); trees are hypotheses, mention the support.", ("bin:mafft", "py:Bio"),
     "Phylogeny: multiple alignment, then a tree; state the method, the model and the outgroup."),
    ("Sequences: Bio.SeqIO for FASTA/FASTQ (stream, never load a whole genome into memory).", ("py:Bio",), ""),
    ("Report: the sample sizes, the thresholds, the tools and versions; never invent gene functions.", (), ""),
)
TOOLS = ("py:scanpy", "py:anndata", "py:leidenalg", "py:pydeseq2", "py:gseapy", "py:Bio", "py:pysam", "py:biotite",
         "py:skbio", "bin:samtools", "bin:bcftools", "bin:bedtools", "bin:minimap2", "bin:blastn", "bin:mafft",
         "bin:seqkit", "bin:fastp")

# Checks of the turn's shell commands: a bioinformatics program writing a result (its version must be recorded)
PROGRAMS = re.compile(r"\b(samtools|bcftools|bedtools|minimap2|blastn|blastp|makeblastdb|mafft|seqkit|fastp)\b")
