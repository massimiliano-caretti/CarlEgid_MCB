"""
Bioinformatics: the engine side of the Bioinformatics domain agent (engine/domains/science/bioinformatics/agent.py).
Every result is COMPUTED here (or by the libraries / programs this package runs), never by the model. Other agents
(e.g. Biology) call these modules directly instead of duplicating them.

  formats/       bounded readers used by inspect_file / summarize_document / the uploads (moved from engine/formats/scientific_files:
                 FASTA / FASTQ, SAM / BAM / CRAM, VCF / BCF, BED / GFF / GTF, AnnData / loom / 10x, PDB / mmCIF)
  records.py     small readers of the field's sequence files for the computations: FASTA, GenBank, EMBL, SnapGene
                 .dna, Sanger traces .ab1, alignments (Clustal, Stockholm, PHYLIP, Nexus, aligned FASTA), Newick
  seqops.py      sequence operations: cleaning, reverse complement, translation (NCBI genetic codes), ORFs, GC,
                 composition, motifs, protein properties (mass, pI, extinction coefficient, GRAVY), DNA mass,
                 melting temperature (nearest neighbour), codon usage, CAI
  cloning.py     restriction maps and digests, in-silico PCR, primer design (built-in or primer3), Gibson and Golden
                 Gate planning, codon optimisation
  bench.py       bench calculations: dilutions, molarity, DNA mass / moles, ligation, buffer recipes, qPCR ddCt,
                 growth curves, 96 / 384-well plate layouts
  stats.py       multiple-testing correction, Kaplan-Meier with the log-rank test, sample size
  jobs.py        the programs (BLAST+, MAFFT, samtools, ...) run sandboxed with the network off: the free-disk check
                 BEFORE a job, versions and provenance recorded, results in a new folder of the chat's outputs
  analysis.py    the library analyses (Biopython, scanpy, pyDESeq2, gseapy, biotite) through
                 engine/sandbox/helpers/bioinformatics_engine.py in the AGENT's Python, sandboxed and offline
  guide.py       the bioinformatics playbook of the main loop's domain playbooks and the checks of its scripts
"""

from __future__ import annotations

from typing import Any


class BioError(ValueError):
    """A computation that cannot be done (the text says why, for the model and the user)."""


def bio_settings(settings: Any):
    from engine.core.settings import BioinformaticsSettings
    return getattr(settings, "bioinformatics", None) or BioinformaticsSettings()


__all__ = ["BioError", "bio_settings"]
