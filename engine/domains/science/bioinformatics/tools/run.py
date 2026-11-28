"""The BioRunTool tool."""

from __future__ import annotations


from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult, path_list, truncate
from engine.domains.science.bioinformatics import tool_specs as specs

from engine.domains.science.bioinformatics.tools.common import NEW_FILES, _BioTool, _require
from engine.core.service_views import SettingsView


class BioRunTool(_BioTool):
    name = "bio_run"
    group = "code"                         # runs programs: only with computer access (like run_shell)
    read_only = False
    path_arguments = ("inputs",)
    description = (
        "Runs ONE installed bioinformatics program (no shell), sandboxed with the network OFF, in a NEW job folder "
        "of the chat's outputs (relative output names land there; the only writable place): BLAST+ (LOCAL "
        "databases), mafft, muscle, clustalo, HMMER (local Pfam), fastqc, fastp, multiqc, seqkit, bwa, bowtie2, "
        "minimap2, samtools, bcftools, bedtools, salmon, kallisto, IQ-TREE, FastTree, snpEff, kraken2, metaphlan, "
        "snakemake, nextflow, primer3_core, boltz. Availability: doctor / capability discovery. inputs = every file "
        "/ folder it reads (made readable). Free disk checked BEFORE; program version and provenance.json "
        "recorded; returns the output and the job folder. Library analyses (DESeq2, scanpy...): bio_analysis."
    )
    input_schema = specs.run_schema()
    annotations = NEW_FILES

    def permission_summary(self, arguments: dict) -> str:
        command = " ".join([str(arguments.get("program") or "")] + [str(a) for a in arguments.get("args") or []])
        return msg("Run {command} (sandboxed, network off, results in a new outputs folder)", command=command[:300])

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        return await self.guarded(context, lambda: self._run(arguments, context))

    async def _run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.science.bioinformatics import BioError
        from engine.domains.science.bioinformatics.jobs import program, run_program

        name = str(arguments.get("program") or "").strip()
        spec = program(name)
        problem = _require(context, [spec.dependency])
        if problem and not (name == "boltz" and _boltz_configured(context)):
            return ToolResult.failure(problem)
        args = [str(a) for a in arguments.get("args") or []]
        if not isinstance(arguments.get("args"), list):
            raise BioError("args is a list of strings (one per argument; no shell syntax)")
        inputs = [self.resolve(p, context) for p in path_list(arguments.get("inputs"))]
        missing = [str(p) for p in inputs if not p.exists()]
        if missing:
            raise BioError("inputs not found: " + ", ".join(missing))
        await context.status(msg("Bioinformatics: running {program}", program=name))
        job = await run_program(context, name, args, inputs, str(arguments.get("label") or ""))
        lines = [f"{name} {'finished' if job['ok'] else 'FAILED'} (exit {job['code']}); version: {job['version']}",
                 job["disk"]["text"], f"Job folder: {job['folder']}", f"Provenance: {job['provenance']}"]
        if job["note"]:
            lines.append(job["note"])
        lines.append("Output:\n" + (job["output"].strip() or "(none)"))
        shown = [f for f in job["files"] if f.suffix.lower() in (".html", ".png", ".svg", ".pdf", ".tsv", ".csv",
                                                                     ".txt", ".nwk", ".treefile", ".vcf", ".json")][:10]
        services: SettingsView = context.services
        text = truncate("\n".join(lines), services.settings.agent.max_tool_output_chars)
        return ToolResult(text, ok=job["ok"], files=shown) if job["ok"] else ToolResult.failure(text)


def _boltz_configured(context: ToolContext) -> bool:
    from engine.domains.science.bioinformatics.jobs import executable
    services: SettingsView = context.services
    return bool(executable("boltz", services.settings))
