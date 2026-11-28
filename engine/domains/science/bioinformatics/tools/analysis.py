"""The BioAnalysisTool tool."""

from __future__ import annotations

from pathlib import Path

from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.science.bioinformatics import tool_specs as specs

from engine.domains.science.bioinformatics.tools.common import NEW_FILES, _BioTool, _agent, _answer, _args, _require


# --------------------------------------------------------------------------- #
# Library analyses and programs
# --------------------------------------------------------------------------- #

class BioAnalysisTool(_BioTool):
    name = "bio_analysis"
    read_only = False
    path_arguments = ("path", "path_a", "path_b", "counts", "metadata", "ranked", "gene_sets")
    description = (
        "Library analyses run in the agent's Python, sandboxed with the network OFF; uses Biopython, pyDESeq2, "
        "gseapy, scanpy, biotite and matplotlib when installed (availability: doctor / capability discovery); "
        "writes NEW files in the chat's outputs folder (never overwrites). Operations: pairwise_align, msa_convert, "
        "tree (NJ / UPGMA distance tree), tree_draw, plasmid_map, deseq2 (RAW counts), volcano, heatmap, "
        "enrichment (local .gmt gene sets only), singlecell (QC to clusters and markers), structure_compare (CA "
        "RMSD), survival_plot. operation + args (paths inside args; each operation's arguments: find_tools "
        "'bio_analysis <operation>'); seed fixes every random step. Returns the numbers, notes, library versions "
        "and the files. Programs (BLAST, aligners, mappers): bio_run; survival statistics alone: bio_stats."
    )
    input_schema = specs.ANALYSIS_SCHEMA
    operations = specs.ANALYSIS_SPECS
    annotations = NEW_FILES

    def target_paths(self, arguments: dict, context: ToolContext) -> list[Path]:
        args = _args(arguments)
        flat = {key: args.get(key) for key in self.path_arguments}
        return super().target_paths(flat, context)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Bioinformatics analysis: {operation} (results in the chat's outputs folder)",
                   operation=str(arguments.get("operation") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        return await self.guarded(context, lambda: self._run(arguments, context))

    async def _run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.science.bioinformatics import BioError
        from engine.domains.science.bioinformatics.analysis import NEEDS, OPERATIONS, input_paths, run_helper

        operation = str(arguments.get("operation") or "").strip().lower()
        if operation not in OPERATIONS:
            return ToolResult.failure(f"unknown operation {operation!r}: one of {', '.join(OPERATIONS)}")
        problem = _require(context, NEEDS[operation])
        if problem:
            return ToolResult.failure(problem)
        args, inputs = input_paths(_args(arguments), lambda raw: self.resolve(raw, context))
        if operation == "survival_plot" and "curves" not in args:
            from engine.domains.science.bioinformatics.stats import kaplan_meier
            computed = kaplan_meier(args.get("times") or [], args.get("events") or [], args.get("groups"))
            args = {**args, "curves": computed["curves"],
                    "p_value": (computed.get("log_rank") or {}).get("p_value")}
        seed = int(arguments.get("seed") or 0)
        await context.status(msg("Bioinformatics: {operation}", operation=operation.replace("_", " ")))
        answer = await run_helper(context, operation, args, inputs, seed)
        if not answer.get("ok"):
            if answer.get("missing"):
                agent = _agent()
                module = str(answer["missing"])
                dep = next((d for d in agent.dependencies if d.target == module), None)
                from engine.domains.framework import dependencies
                if dep is not None:
                    return ToolResult.failure(dependencies.missing_message(dep))
            raise BioError(f"not computed: {answer.get('error') or 'unknown error'}")
        files = [Path(f) if Path(f).is_absolute() else context.workspace / "outputs" / f for f in answer.get("files") or []]
        result = {"result": answer.get("result"), "notes": answer.get("notes"), "library_versions":
                  answer.get("versions"), "seed": seed, "files": [str(f) for f in files]}
        return _answer(f"bio_analysis {operation} (agent's Python, sandboxed, offline)", result, context, files)
