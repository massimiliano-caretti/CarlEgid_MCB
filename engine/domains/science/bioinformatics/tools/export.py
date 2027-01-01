"""The BioExportTool tool."""

from __future__ import annotations

import csv
import io
from pathlib import Path

from engine.core.i18n import msg
from engine.storage.output_names import clean_stem, free_file
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.science.bioinformatics import tool_specs as specs

from engine.domains.science.bioinformatics.tools.common import NEW_FILES, _BioTool, _args


# --------------------------------------------------------------------------- #
# Files
# --------------------------------------------------------------------------- #

def _free(outputs: Path, stem: str, suffix: str) -> Path:
    return free_file(outputs, clean_stem(stem, "bio", limit=60, dots=False), suffix)


class BioExportTool(_BioTool):
    name = "bio_export"
    read_only = False
    path_scope = None
    OPERATIONS = specs.EXPORT_OPERATIONS
    description = (
        "Writes ONE NEW file in the chat's outputs folder (never overwrites; offline): fasta {records: [{name, "
        "sequence, description}]}; genbank {name, sequence, circular, description, features: [{type, start, end, "
        "strand, label}]} (1-based, checked inside the sequence); csv {columns, rows}; plate_layout {the bio_lab "
        "plate_layout arguments} (CSV); environment {name, programs, python, python_packages} (conda "
        "environment.yml, conda-forge + bioconda, package names without versions); workflow {kind "
        "snakemake|nextflow, text} (Snakefile / main.nf, written as given, not run). args.filename sets the name. "
        "Each operation's arguments: find_tools 'bio_export <operation>'. Running a workflow or program: bio_run."
    )
    input_schema = specs.args_schema(OPERATIONS, "bio_export")
    operations = specs.EXPORT_SPECS
    annotations = NEW_FILES

    def permission_summary(self, arguments: dict) -> str:
        return msg("Bioinformatics: create {operation} in the chat's outputs folder",
                   operation=str(arguments.get("operation") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        operation = str(arguments.get("operation") or "").strip().lower()
        if operation not in self.OPERATIONS:
            return ToolResult.failure(f"unknown operation {operation!r}: one of {', '.join(self.OPERATIONS)}")
        return await self.guarded(context, lambda: self._run(operation, _args(arguments), context))

    async def _run(self, operation: str, args: dict, context: ToolContext) -> ToolResult:
        from engine.domains.science.bioinformatics import BioError, bench
        from engine.domains.science.bioinformatics.records import Feature, Record, fasta_text, genbank_text
        from engine.domains.science.bioinformatics.seqops import clean

        outputs = context.workspace / "outputs"
        name = str(args.get("filename") or "")
        if operation == "fasta":
            records = [Record(str(r.get("name") or f"seq{i + 1}"), clean(r.get("sequence", "")),
                              str(r.get("description") or "")) for i, r in enumerate(args.get("records") or [])]
            if not records:
                raise BioError("no records")
            target, text = _free(outputs, name or "sequences", ".fasta"), fasta_text(records)
        elif operation == "genbank":
            features = [Feature(str(f.get("type") or "misc_feature"), int(f["start"]), int(f["end"]),
                                -1 if str(f.get("strand")) in ("-", "-1") else 1, "",
                                {"label": str(f.get("label") or f.get("type") or "")}) for f in args.get("features") or []]
            record = Record(str(args.get("name") or "construct"), clean(args.get("sequence", "")),
                            str(args.get("description") or ""), bool(args.get("circular")), features)
            bad = [f for f in features if not 1 <= f.start <= f.end <= len(record.seq)]
            if bad:
                raise BioError(f"feature outside the sequence: {bad[0].label} {bad[0].start}-{bad[0].end}")
            target, text = _free(outputs, name or record.name, ".gb"), genbank_text(record)
        elif operation in ("csv", "plate_layout"):
            if operation == "plate_layout":
                text = bench.plate_layout(**{k: v for k, v in args.items() if k != "filename"})["csv"]
            else:
                buffer = io.StringIO()
                writer = csv.writer(buffer)
                if args.get("columns"):
                    writer.writerow(args["columns"])
                writer.writerows(args.get("rows") or [])
                text = buffer.getvalue()
            target = _free(outputs, name or operation, ".csv")
        elif operation == "environment":
            from engine.domains.science.bioinformatics.jobs import environment_yaml
            target, text = _free(outputs, name or "environment", ".yml"), environment_yaml(args)
        else:
            kind = str(args.get("kind") or "snakemake").lower()
            target = _free(outputs, name or ("Snakefile" if kind == "snakemake" else "main"),
                           "" if kind == "snakemake" else ".nf")
            text = str(args.get("text") or "")
            if not text.strip():
                raise BioError("the workflow text is empty")
        target.write_text(text, encoding="utf-8")
        return ToolResult(f"Created {target} ({len(text):,} characters).", files=[target])
