"""The BioCloningTool tool."""

from __future__ import annotations

import asyncio
import shutil
import tempfile
from pathlib import Path

from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.science.bioinformatics import tool_specs as specs

from engine.domains.science.bioinformatics.tools.common import OFFLINE, _BioTool, _answer, _args, looks_like_path
from engine.domains.science.bioinformatics.tools.sequence import BioSequenceTool
from engine.core.service_views import SettingsView


# --------------------------------------------------------------------------- #
# Cloning
# --------------------------------------------------------------------------- #

class BioCloningTool(_BioTool):
    name = "bio_cloning"
    read_only = True                       # computes only (primer3, when used, runs sandboxed in a temporary folder)
    OPERATIONS = tuple(specs.CLONING_SPECS)
    description = (
        "Cloning computed by CarlEgid's code (pure Python, offline; writes nothing): restriction_map and digest "
        "(built-in table of common Type II / IIS enzymes, or custom sites), pcr (in-silico PCR, mismatches away "
        "from the 3' end), design_primers (primer3 when installed, run sandboxed; else the built-in design; the "
        "result says which), primer_check (Tm, GC, clamp, self / pair complementarity), gibson and golden_gate "
        "(primers, overhangs and junctions checked), codon_optimise (usage table or host CDS FASTA, forbidden sites "
        "removed, CAI). Template: sequence or path (+ record, circular); fragments / parts may be file paths; "
        "options in args (each operation's: find_tools 'bio_cloning <operation>'). Simple sequence operations: "
        "bio_sequence; writing the construct as a GenBank file: bio_export."
    )
    input_schema = specs.CLONING_SCHEMA
    operations = specs.CLONING_SPECS
    annotations = OFFLINE

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        operation = str(arguments.get("operation") or "").strip().lower()
        if operation not in self.OPERATIONS:
            return ToolResult.failure(f"unknown operation {operation!r}: one of {', '.join(self.OPERATIONS)}")
        return await self.guarded(context, lambda: self._run(operation, arguments, context))

    def _parts(self, items: list, context: ToolContext) -> list[dict]:
        """Fragments given as text, {name, sequence} or {path} / a path string to a sequence file."""
        from engine.domains.science.bioinformatics.records import read_sequences

        parts = []
        for item in items or []:
            if isinstance(item, dict) and item.get("path"):
                record = read_sequences(self.resolve(item["path"], context))[0]
                parts.append({"name": item.get("name") or record.name, "sequence": record.seq})
            elif isinstance(item, str) and looks_like_path(item):
                record = read_sequences(self.resolve(item, context))[0]
                parts.append({"name": record.name, "sequence": record.seq})
            else:
                parts.append(item)
        return parts

    async def _run(self, operation: str, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.science.bioinformatics import cloning

        args = _args(arguments)
        if operation in ("gibson", "golden_gate"):
            parts = self._parts(args.get("fragments") or args.get("parts") or [], context)
            circular = args.get("circular", arguments.get("circular", True)) is not False
            if operation == "gibson":
                result = cloning.gibson(parts, circular, int(args.get("overlap") or 30),
                                        float(args.get("anneal_tm") or 60))
            else:
                result = cloning.golden_gate(parts, str(args.get("enzyme") or "BsaI"), circular,
                                             float(args.get("anneal_tm") or 58), str(args.get("padding") or "GCGC"))
            return _answer(f"bio_cloning {operation}", result, context)
        if operation == "primer_check":
            from engine.domains.science.bioinformatics.seqops import clean
            primers = [clean(p) for p in args.get("primers") or []]
            reports = [cloning.primer_report(p) for p in primers]
            pairs = [{"primers": [i + 1, j + 1], "complementarity_run": cloning._max_complementary_run(primers[i],
                                                                                                         primers[j])}
                     for i in range(len(primers)) for j in range(i + 1, len(primers))]
            return _answer("bio_cloning primer_check", {"primers": reports, "pairs": pairs,
                                                        "method": "nearest-neighbour Tm (50 mM Na+, 25 nM); "
                                                                  "complementarity = longest antiparallel match"},
                           context)
        if operation == "codon_optimise":
            usage = BioSequenceTool().usage(args, context, int(args.get("table") or 1))
            source = str(args.get("protein") or args.get("cds") or arguments.get("sequence") or "")
            if not source and arguments.get("path"):
                source = self.record(arguments, context).seq
            result = cloning.codon_optimise(source, usage, int(args.get("table") or 1),
                                            str(args.get("strategy") or "most_frequent"), list(args.get("avoid") or []),
                                            int(args.get("seed") or 1))
            return _answer("bio_cloning codon_optimise", result, context)
        record = self.record(arguments, context)
        seq, circular = record.seq, record.circular
        if operation == "restriction_map":
            result = cloning.restriction_map(seq, args.get("enzymes"), circular, args.get("custom"))
        elif operation == "digest":
            result = cloning.digest(seq, list(args.get("enzymes") or []), circular, args.get("custom"))
        elif operation == "pcr":
            result = cloning.pcr(seq, str(args.get("forward") or ""), str(args.get("reverse") or ""), circular,
                                 int(args.get("max_mismatches") or 0), int(args.get("anneal_length") or 0))
        else:
            result = await self._design(seq, args, context)
        return _answer(f"bio_cloning {operation} on {record.name} ({len(seq):,} bp)", result, context)

    async def _design(self, seq: str, args: dict, context: ToolContext) -> dict:
        from engine.domains.science.bioinformatics import cloning
        from engine.domains.science.bioinformatics.jobs import executable

        rules = {k: v for k, v in args.items() if k in cloning.DEFAULT_RULES}
        start, end, pairs = args.get("target_start"), args.get("target_end"), int(args.get("pairs") or 5)
        services: SettingsView = context.services
        program = executable("primer3_core", services.settings)
        if program and args.get("designer") != "builtin":
            try:
                return await _primer3(context, program, cloning.primer3_input(seq, start, end, pairs, rules))
            except Exception as exc:                 # primer3 failed: the built-in design, said in the result
                result = await asyncio.to_thread(cloning.design_primers, seq, start, end, pairs, **rules)
                result["note"] = (result.get("note") or "") + f" (primer3 failed: {exc}; built-in design used)"
                return result
        result = await asyncio.to_thread(cloning.design_primers, seq, start, end, pairs, **rules)
        if not program:
            result["primer3"] = "not installed (built-in design used)"
        return result


async def _primer3(context: ToolContext, program: str, boulder: str) -> dict:
    """primer3_core on a Boulder-IO file, sandboxed with the network off, in a temporary folder removed after."""
    from engine.domains.science.bioinformatics.cloning import parse_primer3_output
    from engine.domains.science.bioinformatics.jobs import program_prefix
    from engine.sandbox.core import PURPOSE_SCRIPT, plan_for, run_sandboxed

    folder = Path(tempfile.mkdtemp(prefix="carlegid_primer3_"))
    try:
        source = folder / "input.txt"
        source.write_text(boulder, encoding="utf-8")
        plan = plan_for(context, purpose=PURPOSE_SCRIPT, readable=[program_prefix(program), folder], writable=[folder],
                        cwd=folder, network=False, include_project=False, timeout_s=120)
        run = await run_sandboxed(plan, [program, str(source)], folder, 120, workspace=context.workspace,
                                  label="primer3")
        result = parse_primer3_output(run.output)
        result["primer3"] = program
        return result
    finally:
        shutil.rmtree(folder, ignore_errors=True)          # CarlEgid's own temporary folder
