"""The ChemMoleculeTool tool."""

from __future__ import annotations

from pathlib import Path


from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.domains.science.chemistry import tool_specs
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.science.chemistry.tools.common import (
    ERRORS,
    _agent,
    _existing,
    _helper_failure,
    _molecule_files,
    _require,
    _result,
    chemistry_settings,
)


def _missing(key: str) -> str:
    from engine.domains.framework import dependencies

    return dependencies.missing_message(next(d for d in _agent().dependencies if d.key == key))


MOLECULE_OPERATIONS = tool_specs.MOLECULE_OPERATIONS


class ChemMoleculeTool(DomainTool):
    name = "chem_molecule"
    group = "science"
    read_only = True                    # computes only (sandboxed, offline): no file written
    path_scope = "file_read"
    path_arguments = ("file", "image")
    description = (
        "Molecular structures computed by free programs, sandboxed with the network off; uses RDKit (in the agent's "
        "Python), OPSIN (Java) and OSRA when installed (availability: doctor / capability discovery); writes no "
        "output file. properties / functional_groups / stereo of one molecule (smiles | inchi | molblock | file): "
        "RDKit formula, masses, logP (Crippen estimate), TPSA, H-bond donors / acceptors, Lipinski, InChIKey; SMARTS "
        "group counts; stereocentres R/S, E/Z, stereoisomer count. search: substructure (SMARTS / SMILES) or "
        "similarity (Morgan / Tanimoto) in a .sdf / .smi file. name_to_structure: IUPAC names to SMILES / InChI "
        "(OPSIN; trade names: chem_pubchem). image_to_smiles: OSRA reads a drawn structure; SHOW the SMILES to the "
        "user and ask them to confirm before using it. Drawings and conversions: chem_structure_file."
    )
    input_schema = tool_specs.MOLECULE_SCHEMA
    operations = tool_specs.MOLECULE_SPECS
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=True, open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Chemistry structure: {operation}", operation=str(arguments.get("operation") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.science.chemistry import molecules

        operation = str(arguments.get("operation") or "").strip().lower()
        if operation not in MOLECULE_OPERATIONS:
            return ToolResult.failure(f"unknown operation {operation!r}: one of {', '.join(MOLECULE_OPERATIONS)}")
        args = {k: v for k, v in arguments.items() if k != "operation" and v not in (None, "")}
        try:
            if operation == "name_to_structure":
                names = [str(n) for n in args.get("names") or [] if str(n).strip()]
                if not names:
                    return ToolResult.failure("give the names (a list)")
                jar = Path(chemistry_settings(context).opsin_jar).expanduser()
                problem = _require(context, ["java"]) or ("" if jar.is_file() else _missing("opsin"))
                if problem:
                    return ToolResult.failure(problem)
                from engine.core.platform.program_paths import which

                await context.status(msg("Chemistry: OPSIN name to structure"))
                rows = await molecules.opsin(context, str(which("java")), jar, names)
                return _result("OPSIN name -> structure (offline)", {"program": "OPSIN", "structures": rows})
            if operation == "image_to_smiles":
                problem = _require(context, ["osra"])
                if problem:
                    return ToolResult.failure(problem)
                image = _existing(args.get("image"), context, "image")
                from engine.core.platform.program_paths import which

                await context.status(msg("Chemistry: OSRA structure recognition"))
                smiles = await molecules.osra(context, str(which("osra")), image)
                return _result("OSRA picture -> SMILES (offline)", {
                    "program": "OSRA", "smiles": smiles,
                    "must_confirm": "SHOW these SMILES (and a drawing from chem_structure_file draw) to the user and "
                                    "ask them to confirm before any further use: recognition errors are common"})
            problem = _require(context, ["rdkit"])
            if problem:
                return ToolResult.failure(problem)
            files = _molecule_files(args, context)
            await context.status(msg("Chemistry: RDKit {operation}", operation=operation.replace("_", " ")))
            answer = await molecules.rdkit(context, operation, args, files)
        except (molecules.MoleculeError, *ERRORS) as exc:
            return ToolResult.failure(f"not computed: {exc}")
        if not answer.get("ok"):
            return _helper_failure(answer)
        return _result(f"RDKit {operation}", {"result": answer.get("result"), "notes": answer.get("notes")})
