"""
Molecular structures through the free programs, when the user has installed them (CarlEgid installs nothing):

  RDKit       engine/sandbox/helpers/chemistry_engine.py in the AGENT's Python (agent.python_executable): properties,
              functional groups, stereochemistry, substructure / similarity search, 2D drawings, conversions, tables
  Open Babel  `obabel`: conversions between 100+ formats (ChemDraw .cdx / .cdxml, MOL2, CML, XYZ, Gaussian input...)
  OPSIN       `java -jar opsin.jar`: IUPAC / systematic name -> SMILES and InChI, offline
  OSRA        `osra`: a picture of a drawn structure -> SMILES (to be SHOWN to the user and confirmed before use)

Everything runs in the task sandbox with the network off; the only readable paths are the program, its environment
and the input file; results are written into the chat's outputs folder under names that replace nothing.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any
from engine.core.service_views import SettingsView

HELPER = Path(__file__).resolve().parents[3] / "sandbox" / "helpers" / "chemistry_engine.py"
MARKER = "CARLEGID_CHEM_RESULT "
OBABEL_OUTPUTS = {"mol", "sdf", "mol2", "smi", "can", "inchi", "inchikey", "xyz", "cml", "pdb", "cdxml", "gjf",
                  "svg", "png", "mdl", "rxn"}


class MoleculeError(RuntimeError):
    """A structure operation that could not run (the message is for the model / the user)."""


def chemistry_settings(settings: Any):
    from engine.core.settings import ChemistrySettings

    return getattr(settings, "chemistry", None) or ChemistrySettings()


async def _run(context: Any, argv: list[str], readable: list[Path], label: str) -> Any:
    from engine.sandbox.core import EXIT_TIMEOUT, PURPOSE_SCRIPT, plan_for, run_sandboxed

    services: SettingsView = context.services
    options = chemistry_settings(services.settings)
    limit = float(options.timeout_s)
    outputs = context.workspace / "outputs"
    outputs.mkdir(parents=True, exist_ok=True)
    plan = plan_for(context, purpose=PURPOSE_SCRIPT, readable=readable, cwd=context.workspace, network=False,
                    include_project=False, timeout_s=limit)
    run = await run_sandboxed(plan, argv, context.workspace, limit, workspace=context.workspace, label=label)
    if run.exit_reason == EXIT_TIMEOUT:
        raise MoleculeError(f"{label} took longer than {limit:g} s (chemistry.timeout_s) and was stopped")
    return run


async def rdkit(context: Any, operation: str, args: dict, files: list[Path] | None = None) -> dict:
    """One operation of the RDKit helper; the answer {"ok", "result", "files", "notes", "error", "missing"}."""
    from engine.tools.code.python_session import python_prefix

    services: SettingsView = context.services
    python = Path(str(services.settings.agent.python_executable))
    outputs = context.workspace / "outputs"
    readable = [HELPER.parent, python_prefix(python)] + [Path(f).parent for f in files or []]
    request = {"operation": operation, "args": args, "outputs": str(outputs)}
    run = await _run(context, [str(python), "-I", str(HELPER), json.dumps(request, ensure_ascii=False)], readable,
                     f"chemistry {operation}")
    for line in reversed(run.output.splitlines()):
        if line.startswith(MARKER):
            try:
                return json.loads(line[len(MARKER):])
            except ValueError:
                break
    raise MoleculeError(f"the agent's Python ({python}) could not run RDKit (exit {run.code}): "
                        f"{run.output.strip()[-600:]}")


def _program_dir(program: str) -> Path:
    return Path(os.path.realpath(program)).parent


async def obabel(context: Any, program: str, source: Path, to: str) -> tuple[Path, str]:
    """Converts `source` into the outputs folder with Open Babel; (written file, program messages)."""
    from engine.formats.scientific_files.plot import unique_output

    to = to.lower().lstrip(".")
    if to not in OBABEL_OUTPUTS:
        raise MoleculeError(f"output format {to!r} not offered: one of {', '.join(sorted(OBABEL_OUTPUTS))}")
    target = unique_output(context.workspace / "outputs", source.stem, f".{to}")
    argv = [program, str(source), "-O", str(target)]
    if to in ("xyz", "pdb", "gjf") and source.suffix.lower() in (".smi", ".smiles", ".cdx", ".cdxml"):
        argv.append("--gen3d")
    run = await _run(context, argv, [_program_dir(program).parent, source.parent], "Open Babel")
    if not target.is_file() or target.stat().st_size == 0:
        raise MoleculeError(f"Open Babel wrote nothing: {run.output.strip()[-600:]}")
    return target, run.output.strip()[-400:]


async def opsin(context: Any, java: str, jar: Path, names: list[str]) -> list[dict]:
    """IUPAC names -> SMILES / InChI with OPSIN (one name per line; a name OPSIN cannot parse gets an error)."""
    work = context.workspace / ".chemistry"
    work.mkdir(parents=True, exist_ok=True)
    source = work / "opsin_names.txt"
    source.write_text("\n".join(n.replace("\n", " ") for n in names) + "\n", encoding="utf-8")
    try:
        results = []
        for fmt in ("smi", "stdinchi"):
            target = work / f"opsin_{fmt}.txt"
            run = await _run(context, [java, "-jar", str(jar), f"-o{fmt}", str(source), str(target)],
                             [_program_dir(java).parent, jar.parent, work], "OPSIN")
            lines = target.read_text(encoding="utf-8").splitlines() if target.is_file() else []
            if not lines and run.code:
                raise MoleculeError(f"OPSIN failed: {run.output.strip()[-600:]}")
            results.append(lines + [""] * (len(names) - len(lines)))
            target.unlink(missing_ok=True)                      # CarlEgid's own scratch file
        return [{"name": name, "smiles": smi or None, "inchi": inchi or None,
                 "error": None if smi else "OPSIN could not parse this name (trivial / trade names need PubChem)"}
                for name, smi, inchi in zip(names, results[0], results[1])]
    finally:
        source.unlink(missing_ok=True)                          # CarlEgid's own scratch file


async def osra(context: Any, program: str, image: Path) -> list[str]:
    """SMILES OSRA recognises in a picture (several structures: several lines)."""
    run = await _run(context, [program, str(image)], [_program_dir(program).parent, image.parent], "OSRA")
    smiles = [line.split()[0] for line in run.output.splitlines()
              if line.strip() and re.fullmatch(r"[A-Za-z0-9@+\-\[\]\(\)=#$/\\%.:*]+", line.split()[0])]
    if not smiles:
        raise MoleculeError("OSRA found no structure in the picture (a clean, high-contrast drawing works best)")
    return smiles
