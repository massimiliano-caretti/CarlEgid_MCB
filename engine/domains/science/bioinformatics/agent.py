"""
The "Bioinformatics" domain agent: sequences and their operations, primers and cloning, alignments and trees,
local BLAST+ and protein domains, NGS pipelines (QC, mapping, variant calling, coverage), workflows, RNA-seq and
single-cell analyses, offline variant annotation, structures, metagenomics, bench calculations and the statistics of
the field. The Biology agent calls its engine package (engine/domains/science/bioinformatics) instead of duplicating it.

Golden rule: the model never computes. Sequence numbers, Tm, primers, digests, fold changes, p-values and statistics
come from engine/domains/science/bioinformatics (pure Python), from the libraries of the agent's Python (sandboxed helper) or from the
programs (sandboxed jobs with the disk checked first and the provenance recorded). Offered only in the turns that need
it (engine/domains/framework/on_demand.py): unrelated turns are byte-identical. Simple reads stay in the main loop: inspect_file
still describes FASTA / FASTQ / BAM / VCF / BED / h5ad / PDB files, science_db still queries NCBI / UniProt / Ensembl
/ PDB / AlphaFold, and the keyword-only bio_quick answers "reverse complement / translate / Tm of this sequence".
Human genetic data are health data: they stay on this computer (every job runs with the network off).
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.framework.agent_files import load_agent
from engine.domains.framework.spec import PATH, PROGRAM, PYTHON, Dependency, OnlineService
from engine.domains.science.bioinformatics.tools import (BioAnalysisTool, BioCloningTool, BioExportTool, BioLabTool,
                                               BioQuickTool, BioReadTool, BioRunTool, BioSequenceTool, BioStatsTool)  # noqa: F401  (main_tools: the .md)

AGENT_ENV = "in the agent's Python environment (agent.python_executable): "
DATA_DIR = "~/.local/share/carlegid/bioinformatics"
BIOCONDA = "conda install -n carlegid_tools -c conda-forge -c bioconda {package}"
WSL = ("no native Windows build: install WSL (wsl --install), then inside it `conda install -c conda-forge -c "
       "bioconda {package}` and run CarlEgid inside WSL")


def _conda(package: str, windows: str = "") -> dict:
    """Install hints: bioconda on Linux / macOS (the carlegid_tools environment), the native build or WSL on Windows."""
    command = BIOCONDA.format(package=package)
    return {"linux": command, "macos": command, "windows": windows or WSL.format(package=package)}


def _pip(module: str) -> dict:
    return {"any": AGENT_ENV + f"pip install {module}"}


SCIENCE_DB = "through the science_db tool (read-only queries; identifiers and names are sent, never your sequences)"
NCBI = OnlineService("ncbi", "NCBI E-utilities", "PubMed, nucleotide, protein, gene and SRA records " + SCIENCE_DB,
                     consent=False, note="public; an optional API key raises the rate limit")
UNIPROT = OnlineService("uniprot", "UniProt", "protein entries and FASTA " + SCIENCE_DB, consent=False)
ENSEMBL = OnlineService("ensembl", "Ensembl REST", "genes, variants (rsID) and sequences " + SCIENCE_DB, consent=False)
RCSB = OnlineService("rcsb_pdb", "RCSB PDB", "structure search and files " + SCIENCE_DB, consent=False)
ALPHAFOLD = OnlineService("alphafold_db", "AlphaFold DB", "predicted structures by UniProt accession " + SCIENCE_DB,
                          consent=False)

AGENT = load_agent(
    Path(__file__).with_name("bioinformatics.md"),
    agent_tools=(BioSequenceTool, BioReadTool, BioCloningTool, BioLabTool, BioStatsTool, BioExportTool,
                 BioAnalysisTool, BioRunTool),
    dependencies=(
        # Python libraries of the agent's environment (bio_analysis, run_python)
        Dependency("biopython", "Biopython", PYTHON, "Bio", "alignments, trees, GenBank / SnapGene / ABI parsing, "
                   "plasmid maps", "Biopython License / BSD-3-Clause", _pip("biopython"), url="https://biopython.org"),
        Dependency("matplotlib", "Matplotlib", PYTHON, "matplotlib", "trees, plasmid maps, volcano, heatmaps, "
                   "survival curves", "PSF-based (Matplotlib licence)", _pip("matplotlib"), url="https://matplotlib.org"),
        Dependency("pandas", "pandas", PYTHON, "pandas", "count tables and results", "BSD-3-Clause", _pip("pandas"),
                   url="https://pandas.pydata.org"),
        Dependency("pydeseq2", "PyDESeq2", PYTHON, "pydeseq2", "bulk RNA-seq differential expression", "MIT",
                   _pip("pydeseq2"), url="https://github.com/owkin/PyDESeq2"),
        Dependency("gseapy", "GSEApy", PYTHON, "gseapy", "enrichment and preranked GSEA on local .gmt gene sets",
                   "BSD-3-Clause", _pip("gseapy"), url="https://gseapy.readthedocs.io"),
        Dependency("scanpy", "Scanpy", PYTHON, "scanpy", "single-cell QC, clustering, UMAP, markers", "BSD-3-Clause",
                   _pip("scanpy"), url="https://scanpy.readthedocs.io"),
        Dependency("anndata", "anndata", PYTHON, "anndata", "single-cell data (.h5ad)", "BSD-3-Clause",
                   _pip("anndata"), url="https://anndata.readthedocs.io"),
        Dependency("leidenalg", "leidenalg", PYTHON, "leidenalg", "Leiden clustering of single-cell data",
                   "GPL-3.0", _pip("leidenalg"), url="https://github.com/vtraag/leidenalg"),
        Dependency("biotite", "Biotite", PYTHON, "biotite", "structure superposition and RMSD", "BSD-3-Clause",
                   _pip("biotite"), url="https://www.biotite-python.org"),
        Dependency("pysam", "pysam", PYTHON, "pysam", "scripted access to BAM / CRAM / VCF regions (run_python)",
                   "MIT", _pip("pysam"), url="https://github.com/pysam-developers/pysam", oses=("linux", "macos")),
        Dependency("pybigwig", "pyBigWig", PYTHON, "pyBigWig", "bigWig / bigBed tracks (run_python)", "MIT",
                   _pip("pyBigWig"), url="https://github.com/deeptools/pyBigWig", oses=("linux", "macos")),
        # Programs (bio_run), the best free build for each OS
        Dependency("blast", "NCBI BLAST+", PROGRAM, "blastn", "local similarity search (blastn / blastp / "
                   "makeblastdb)", "public domain (NCBI)",
                   _conda("blast", "download the Windows installer ncbi-blast-*-win64.exe from "
                                   "https://ftp.ncbi.nlm.nih.gov/blast/executables/blast+/LATEST/"),
                   url="https://blast.ncbi.nlm.nih.gov/doc/blast-help/downloadblastdata.html"),
        Dependency("mafft", "MAFFT", PROGRAM, "mafft", "multiple sequence alignment", "BSD",
                   _conda("mafft", "download the Windows package from "
                                   "https://mafft.cbrc.jp/alignment/software/windows.html"), url="https://mafft.cbrc.jp"),
        Dependency("muscle", "MUSCLE 5", PROGRAM, "muscle", "multiple sequence alignment", "GPL-3.0",
                   _conda("muscle", "download muscle-win64 from https://github.com/rcedgar/muscle/releases"),
                   url="https://drive5.com/muscle5/"),
        Dependency("clustalo", "Clustal Omega", PROGRAM, "clustalo", "multiple sequence alignment", "GPL-2.0",
                   _conda("clustalo", "download the Windows binary from http://www.clustal.org/omega/"),
                   url="http://www.clustal.org/omega/"),
        Dependency("hmmer", "HMMER", PROGRAM, "hmmscan", "protein domains with a local Pfam", "BSD-3-Clause",
                   _conda("hmmer"), url="http://hmmer.org"),
        Dependency("pfam", "Pfam-A HMM library (~1.5 GB)", PATH, f"{DATA_DIR}/Pfam-A.hmm",
                   "the local Pfam database for hmmscan (then `hmmpress Pfam-A.hmm`)", "CC0 (EMBL-EBI)",
                   {"linux": f"mkdir -p {DATA_DIR} && curl -L https://ftp.ebi.ac.uk/pub/databases/Pfam/current_release/"
                             f"Pfam-A.hmm.gz | gunzip > {DATA_DIR}/Pfam-A.hmm",
                    "macos": f"mkdir -p {DATA_DIR} && curl -L https://ftp.ebi.ac.uk/pub/databases/Pfam/current_release/"
                             f"Pfam-A.hmm.gz | gunzip > {DATA_DIR}/Pfam-A.hmm",
                    "windows": "download https://ftp.ebi.ac.uk/pub/databases/Pfam/current_release/Pfam-A.hmm.gz, "
                               "unpack it into %USERPROFILE%\\.local\\share\\carlegid\\bioinformatics"},
                   url="https://www.ebi.ac.uk/interpro/download/pfam/"),
        Dependency("fastqc", "FastQC", PROGRAM, "fastqc", "read quality reports", "GPL-3.0",
                   _conda("fastqc", "download FastQC (Java, runs on Windows) from "
                                    "https://www.bioinformatics.babraham.ac.uk/projects/fastqc/"),
                   url="https://www.bioinformatics.babraham.ac.uk/projects/fastqc/"),
        Dependency("fastp", "fastp", PROGRAM, "fastp", "read trimming and QC", "MIT", _conda("fastp"),
                   url="https://github.com/OpenGene/fastp"),
        Dependency("multiqc", "MultiQC", PROGRAM, "multiqc", "one report from many QC outputs", "GPL-3.0",
                   _conda("multiqc", "pip install multiqc"), url="https://multiqc.info"),
        Dependency("seqkit", "SeqKit", PROGRAM, "seqkit", "FASTA / FASTQ statistics and manipulation", "MIT",
                   _conda("seqkit", "download seqkit_windows_amd64 from https://github.com/shenwei356/seqkit/releases"),
                   url="https://bioinf.shenwei.me/seqkit/"),
        Dependency("bwa", "BWA", PROGRAM, "bwa", "short-read mapping", "GPL-3.0", _conda("bwa"),
                   url="https://github.com/lh3/bwa"),
        Dependency("bowtie2", "Bowtie 2", PROGRAM, "bowtie2", "short-read mapping", "GPL-3.0", _conda("bowtie2"),
                   url="https://github.com/BenLangmead/bowtie2"),
        Dependency("minimap2", "minimap2", PROGRAM, "minimap2", "long / short read and assembly mapping", "MIT",
                   _conda("minimap2"), url="https://github.com/lh3/minimap2"),
        Dependency("samtools", "samtools", PROGRAM, "samtools", "SAM / BAM / CRAM sort, index, stats, depth",
                   "MIT/Expat", _conda("samtools"), url="https://www.htslib.org"),
        Dependency("bcftools", "bcftools", PROGRAM, "bcftools", "variant calling and VCF / BCF", "MIT/Expat",
                   _conda("bcftools"), url="https://www.htslib.org"),
        Dependency("bedtools", "bedtools", PROGRAM, "bedtools", "genome arithmetic and coverage", "MIT",
                   _conda("bedtools"), url="https://bedtools.readthedocs.io"),
        Dependency("salmon", "Salmon", PROGRAM, "salmon", "RNA-seq quantification", "GPL-3.0", _conda("salmon"),
                   url="https://combine-lab.github.io/salmon/"),
        Dependency("kallisto", "kallisto", PROGRAM, "kallisto", "RNA-seq pseudo-alignment", "BSD-2-Clause",
                   _conda("kallisto"), url="https://pachterlab.github.io/kallisto/"),
        Dependency("iqtree", "IQ-TREE 2", PROGRAM, "iqtree2|iqtree", "maximum-likelihood trees with support",
                   "GPL-2.0", _conda("iqtree", "download the Windows zip from http://www.iqtree.org/#download"),
                   url="http://www.iqtree.org"),
        Dependency("fasttree", "FastTree", PROGRAM, "FastTree|fasttree", "approximate maximum-likelihood trees",
                   "GPL-2.0+", _conda("fasttree", "download FastTree.exe from http://www.microbesonline.org/fasttree/"),
                   url="http://www.microbesonline.org/fasttree/"),
        Dependency("snpeff", "SnpEff", PROGRAM, "snpEff", "offline variant annotation (its genome database is "
                   "downloaded once by the user)", "MIT",
                   _conda("snpeff", "download SnpEff (Java, runs on Windows) from https://pcingola.github.io/SnpEff/"),
                   url="https://pcingola.github.io/SnpEff/"),
        Dependency("kraken2", "Kraken 2", PROGRAM, "kraken2", "metagenomic classification (needs a local database, "
                   "8-70+ GB)", "MIT", _conda("kraken2"), url="https://github.com/DerrickWood/kraken2"),
        Dependency("metaphlan", "MetaPhlAn", PROGRAM, "metaphlan", "metagenomic profiling (local marker database, "
                   "~20 GB)", "MIT", _conda("metaphlan"), url="https://github.com/biobakery/MetaPhlAn"),
        Dependency("snakemake", "Snakemake", PROGRAM, "snakemake", "workflows: write, lint, dry-run, run", "MIT",
                   _conda("snakemake", "pip install snakemake (WSL recommended for bioconda tools)"),
                   url="https://snakemake.github.io"),
        Dependency("nextflow", "Nextflow", PROGRAM, "nextflow", "workflows (local pipelines; Java 17+)",
                   "Apache-2.0", _conda("nextflow"), url="https://www.nextflow.io"),
        Dependency("primer3", "Primer3", PROGRAM, "primer3_core", "primer design (the agent has a built-in design "
                   "when it is missing)", "GPL-2.0", _conda("primer3"), url="https://primer3.org"),
        Dependency("boltz", "Boltz", PROGRAM, "boltz", "local structure prediction (NVIDIA GPU; its model weights "
                   "are downloaded once by the user; set bioinformatics.boltz_executable to its environment)", "MIT",
                   {"any": "pip install boltz (in its own environment, e.g. conda create -n boltz python=3.11)"},
                   url="https://github.com/jwohlwend/boltz"),
    ),
    online=(NCBI, UNIPROT, ENSEMBL, RCSB, ALPHAFOLD),
)
