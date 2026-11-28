"""The BioSequenceTool tool."""

from __future__ import annotations


from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.science.bioinformatics import tool_specs as specs

from engine.domains.science.bioinformatics.tools.common import OFFLINE, _BioTool, _answer, _args


# --------------------------------------------------------------------------- #
# Sequences
# --------------------------------------------------------------------------- #

class BioSequenceTool(_BioTool):
    name = "bio_sequence"
    read_only = True
    OPERATIONS = tuple(specs.SEQUENCE_SPECS)
    description = (
        "Sequence operations computed by CarlEgid's code (pure Python, offline; never by hand): info, "
        "reverse_complement, complement, transcribe, translate (NCBI genetic codes 1-6, 11; any frame), orfs (six "
        "frames), gc, composition, find_motif (IUPAC, both strands), protein_properties (mass, pI, extinction "
        "coefficient, GRAVY), dna_mass, tm (nearest neighbour), codon_usage, cai (against a usage table or a FASTA "
        "of host coding sequences). Give sequence (text) or path (FASTA / GenBank / EMBL / SnapGene / .ab1, + "
        "record); circular for plasmids; options in args (each operation's: find_tools 'bio_sequence "
        "<operation>'). Writes nothing. Restriction sites, PCR, primers, assemblies: bio_cloning; whole files and "
        "alignments: bio_read; genome-sized data: bio_run."
    )
    input_schema = specs.SEQUENCE_SCHEMA
    operations = specs.SEQUENCE_SPECS
    annotations = OFFLINE

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        operation = str(arguments.get("operation") or "").strip().lower()
        if operation not in self.OPERATIONS:
            return ToolResult.failure(f"unknown operation {operation!r}: one of {', '.join(self.OPERATIONS)}")
        return await self.guarded(context, lambda: self._run(operation, arguments, context))

    async def _run(self, operation: str, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.science.bioinformatics import seqops

        record = self.record(arguments, context)
        args = _args(arguments)
        seq = record.seq
        table = int(args.get("table") or 1)
        if operation == "info":
            kind = seqops.kind_of(seq)
            result = {"name": record.name, "length": len(seq), "kind": kind,
                      "topology": "circular" if record.circular else "linear"}
            if kind != "protein":
                result.update(seqops.gc_content(seq))
        elif operation == "reverse_complement":
            result = {"reverse_complement": seqops.reverse_complement(seq)}
        elif operation == "complement":
            result = {"complement": seqops.complement(seq)}
        elif operation == "transcribe":
            result = {"rna": seqops.transcribe(seq)}
        elif operation == "translate":
            result = {"protein": seqops.translate(seq, table, bool(args.get("to_stop")), int(args.get("frame") or 1)),
                      "table": f"{table} ({seqops.TABLE_NAMES.get(table, '')})"}
        elif operation == "orfs":
            found = seqops.orfs(seq, table, int(args.get("min_aa") or 30), bool(args.get("alternative_starts")),
                                record.circular)
            result = {"orfs": found[:int(args.get("max") or 20)], "total": len(found), "table": table,
                      "note": "1-based forward coordinates; longest first; stop codon included in length_nt"}
        elif operation == "gc":
            result = seqops.gc_content(seq)
        elif operation == "composition":
            result = seqops.composition(seq)
        elif operation == "find_motif":
            hits = seqops.find_motif(seq, str(args.get("motif") or ""), record.circular,
                                     args.get("both_strands", True) is not False)
            result = {"motif": args.get("motif"), "hits": hits[:200], "count": len(hits)}
        elif operation == "protein_properties":
            protein = seq if seqops.kind_of(seq) == "protein" else seqops.translate(seq, table, to_stop=True)
            result = seqops.protein_properties(protein)
        elif operation == "dna_mass":
            result = seqops.dna_mass(seq, bool(args.get("double_stranded")))
        elif operation == "tm":
            result = seqops.melting_temperature(seq, float(args.get("na_mm") or 50), float(args.get("primer_nm") or 25),
                                                float(args.get("target_nm") or args.get("primer_nm") or 25))
        elif operation == "codon_usage":
            result = {"codons": seqops.usage_summary(seqops.codon_usage([seq], table), table)}
        else:
            usage = self.usage(args, context, table)
            result = {"cai": seqops.cai(seq, usage, table), "method": "Codon Adaptation Index (Sharp & Li 1987) "
                      "against the given usage table"}
        return _answer(f"bio_sequence {operation} of {record.name} ({len(seq):,} letters)", result, context)

    def usage(self, args: dict, context: ToolContext, table: int) -> dict:
        from engine.domains.science.bioinformatics import BioError, seqops
        from engine.domains.science.bioinformatics.records import read_sequences

        if args.get("usage_table"):
            return seqops.parse_usage_table(str(args["usage_table"]))
        if args.get("reference_path"):
            records = read_sequences(self.resolve(args["reference_path"], context))
            return seqops.codon_usage([r.seq for r in records], table)
        raise BioError("give usage_table (text) or reference_path (a FASTA of coding sequences of the host)")
