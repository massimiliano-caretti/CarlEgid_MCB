"""The ChemStructureFileTool tool."""

from __future__ import annotations

from pathlib import Path


from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.science.chemistry import tool_specs
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.science.chemistry.tools.common import ERRORS, _helper_failure, _molecule_files, _require, _result


STRUCTURE_FILE_OPERATIONS = tool_specs.STRUCTURE_FILE_OPERATIONS


class ChemStructureFileTool(DomainTool):
    name = "chem_structure_file"
    group = "science"
    path_scope = "file_read"
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    path_arguments = ("file",)
    description = (
        "Writes NEW structure files in the chat's outputs folder (never overwrites; the source is not changed), "
        "sandboxed with the network off; uses RDKit (agent's Python) and Open Babel when installed (availability: "
        "doctor / capability discovery). draw: RDKit 2D drawing (SVG / PNG) of one molecule (smiles | inchi | "
        "molblock | file). convert: to mol / sdf / smi / xyz / pdb with RDKit (3D: one ETKDG + MMFF94 conformer), "
        "other formats (mol2, cml, cdxml, inchi, gjf...) and ChemDraw .cdx / .cdxml sources with Open Babel (a file "
        "only); via auto picks. table: CSV of the RDKit properties of every molecule of a .sdf / .smi file. "
        "Properties without a file: chem_molecule."
    )
    input_schema = tool_specs.STRUCTURE_FILE_SCHEMA
    operations = tool_specs.STRUCTURE_FILE_SPECS
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Chemistry: {operation} into the chat's outputs folder", operation=str(arguments.get("operation")
                                                                                          or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.science.chemistry import molecules

        operation = str(arguments.get("operation") or "").strip().lower()
        if operation not in STRUCTURE_FILE_OPERATIONS:
            return ToolResult.failure(f"unknown operation {operation!r}: one of "
                                      f"{', '.join(STRUCTURE_FILE_OPERATIONS)}")
        args = {k: v for k, v in arguments.items() if k != "operation" and v not in (None, "")}
        try:
            files = _molecule_files(args, context)
            to = str(args.get("to") or "sdf").lower().lstrip(".")
            via = str(args.get("via") or "auto").lower()
            rdkit_formats = {"mol", "sdf", "smi", "xyz", "pdb"}
            rdkit_inputs = {".mol", ".sdf", ".sd", ".smi", ".smiles", ".mol2", ".pdb", ""}
            source_suffix = files[0].suffix.lower() if files else ""
            use_obabel = operation == "convert" and (via == "openbabel" or (via == "auto" and (
                to not in rdkit_formats or source_suffix not in rdkit_inputs)))
            if use_obabel:
                problem = _require(context, ["openbabel"])
                if problem:
                    return ToolResult.failure(problem)
                if not files:
                    return ToolResult.failure("Open Babel converts a file: give file (or use via=rdkit with smiles)")
                from engine.core.platform.program_paths import which

                await context.status(msg("Chemistry: Open Babel conversion"))
                target, log = await molecules.obabel(context, str(which("obabel")), files[0], to)
                return _result("Open Babel conversion", {"program": "Open Babel", "written": str(target),
                                                         "messages": log}, [target])
            problem = _require(context, ["rdkit"])
            if problem:
                return ToolResult.failure(problem)
            await context.status(msg("Chemistry: RDKit {operation}", operation=operation))
            answer = await molecules.rdkit(context, operation, args, files)
        except (molecules.MoleculeError, *ERRORS) as exc:
            return ToolResult.failure(f"not done: {exc}")
        if not answer.get("ok"):
            return _helper_failure(answer)
        written = [Path(f) for f in answer.get("files") or []]
        return _result(f"RDKit {operation}", {"program": "RDKit", "result": answer.get("result"),
                                              "notes": answer.get("notes")}, written)
