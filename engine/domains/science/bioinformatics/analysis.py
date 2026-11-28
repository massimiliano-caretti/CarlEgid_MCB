"""
The library analyses of the Bioinformatics agent (Biopython, pyDESeq2, gseapy, scanpy, biotite, matplotlib): they live
in the AGENT's Python environment (agent.python_executable), so engine/sandbox/helpers/bioinformatics_engine.py runs
there, in the task sandbox with the network OFF. Readable: the helper, the agent environment, the input files named
in the request and the local databases folder (bioinformatics.data_dir); written: only the chat's outputs folder,
never overwriting. One JSON request in, one JSON answer back (see the helper's docstring).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from engine.domains.science.bioinformatics import BioError, bio_settings
from engine.core.service_views import SettingsView

HELPER = Path(__file__).resolve().parents[3] / "sandbox" / "helpers" / "bioinformatics_engine.py"
MARKER = "CARLEGID_BIO_RESULT "
OPERATIONS = ("pairwise_align", "msa_convert", "tree", "tree_draw", "plasmid_map", "deseq2", "volcano", "heatmap",
              "enrichment", "singlecell", "structure_compare", "survival_plot")
# The arguments of each operation that name input files / folders (resolved, checked, made readable)
PATH_ARGUMENTS = ("path", "path_a", "path_b", "counts", "metadata", "ranked", "gene_sets")
# The agent's dependency keys each operation needs (engine/domains/science/bioinformatics/agent.py)
NEEDS = {"pairwise_align": ["biopython"], "msa_convert": ["biopython"], "tree": ["biopython", "matplotlib"],
         "tree_draw": ["biopython", "matplotlib"], "plasmid_map": ["biopython", "matplotlib"],
         "deseq2": ["pydeseq2", "pandas", "matplotlib"], "volcano": ["pandas", "matplotlib"],
         "heatmap": ["pandas", "matplotlib"], "enrichment": ["gseapy", "pandas"],
         "singlecell": ["scanpy", "anndata", "matplotlib"], "structure_compare": ["biotite"],
         "survival_plot": ["matplotlib"]}


def input_paths(args: dict, resolve) -> tuple[dict, list[Path]]:
    """The request's file arguments resolved (absolute) with `resolve`; BioError when one does not exist."""
    resolved, paths = dict(args), []
    for key in PATH_ARGUMENTS:
        value = args.get(key)
        if value in (None, "", []):
            continue
        items = value if isinstance(value, list) else [value]
        found = []
        for item in items:
            path = resolve(str(item))
            if not path.exists():
                raise BioError(f"{key}: {path} does not exist")
            found.append(str(path))
            paths.append(path)
        resolved[key] = found if isinstance(value, list) else found[0]
    return resolved, paths


async def run_helper(context: Any, operation: str, args: dict, inputs: list[Path], seed: int = 0,
                     timeout_s: float | None = None) -> dict:
    """Runs one operation of the helper sandboxed; returns its answer, BioError when it could not run."""
    from engine.tools.code.python_session import python_prefix
    from engine.sandbox.core import EXIT_TIMEOUT, PURPOSE_SCRIPT, plan_for, run_sandboxed

    if operation not in OPERATIONS:
        raise BioError(f"unknown operation {operation!r}: one of {', '.join(OPERATIONS)}")
    services: SettingsView = context.services
    settings = services.settings
    options = bio_settings(settings)
    python = Path(str(settings.agent.python_executable))
    outputs = context.workspace / "outputs"
    outputs.mkdir(parents=True, exist_ok=True)
    data_dir = Path(os.path.expanduser(str(options.data_dir)))
    readable = [HELPER.parent, python_prefix(python)] + list(inputs) + ([data_dir] if data_dir.exists() else [])
    limit = float(timeout_s or options.timeout_s)
    request = {"operation": operation, "args": args, "outputs": str(outputs), "seed": int(seed)}
    plan = plan_for(context, purpose=PURPOSE_SCRIPT, readable=readable, writable=[outputs], cwd=context.workspace,
                    network=False, include_project=False, timeout_s=limit)
    run = await run_sandboxed(plan, [str(python), "-I", str(HELPER), json.dumps(request, ensure_ascii=False)],
                              context.workspace, limit, workspace=context.workspace, label=f"bioinformatics {operation}")
    for line in reversed(run.output.splitlines()):
        if line.startswith(MARKER):
            try:
                return json.loads(line[len(MARKER):])
            except ValueError:
                break
    if run.exit_reason == EXIT_TIMEOUT:
        raise BioError(f"the analysis took longer than {limit:g} s (bioinformatics.timeout_s) and was stopped")
    raise BioError(f"the agent's Python ({python}) could not run the analysis (exit {run.code}): "
                   f"{run.output.strip()[-600:]}" + (f"\n{run.note()}" if run.note() else ""))
