"""The BioReadTool tool."""

from __future__ import annotations

import asyncio

from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.science.bioinformatics import tool_specs as specs

from engine.domains.science.bioinformatics.tools.common import OFFLINE, _BioTool, _answer


class BioReadTool(_BioTool):
    name = "bio_read"
    read_only = True
    description = (
        "Reads a bioinformatics file and summarises it with CarlEgid's own readers (pure Python, offline; reads "
        "only): sequence files (GenBank .gb / .gbk, EMBL, SnapGene .dna, Sanger .ab1 with base qualities and Mott "
        "trimming, FASTA) with their features (up to 50 records); alignments (Clustal, Stockholm, PHYLIP, Nexus, "
        "aligned FASTA: kind alignment for a .fasta) with identity, conserved columns, gaps, consensus; Newick "
        "trees. Operations on one sequence: bio_sequence; BAM / VCF / FASTQ and large data: bio_run."
    )
    input_schema = specs.READ_SCHEMA
    annotations = OFFLINE

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        return await self.guarded(context, lambda: self._run(arguments, context))

    async def _run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.science.bioinformatics.records import (ALIGNMENT_SUFFIXES, alignment_stats, format_of, read_alignment,
                                                   read_sequences, read_tree)

        path = self.resolve(arguments["path"], context)
        kind = str(arguments.get("kind") or "auto")
        detected = format_of(path)
        if kind == "auto":
            kind = ("tree" if detected == "newick" else "alignment" if path.suffix.lower() in ALIGNMENT_SUFFIXES
                    else "sequences")
        if kind == "tree":
            return _answer(f"bio_read tree {path.name}", await asyncio.to_thread(read_tree, path), context)
        if kind == "alignment":
            records = await asyncio.to_thread(read_alignment, path)
            return _answer(f"bio_read alignment {path.name}", alignment_stats(records), context)
        records = await asyncio.to_thread(read_sequences, path)
        out = []
        for record in records[:50]:
            item = record.summary()
            item["features"] = [f.to_dict() for f in record.features[:200]]
            if arguments.get("include_sequence") and len(record.seq) <= 20000:
                item["sequence"] = record.seq
            out.append(item)
        return _answer(f"bio_read {path.name} ({len(records)} record(s))", {"records": out}, context)
