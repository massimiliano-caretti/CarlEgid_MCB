"""
Helper run in the agent's Python environment (not in the engine): runs cells of a Jupyter notebook for edit_notebook.

The notebook is NOT written here. Its cells from the first one up to the last requested cell run in a FRESH kernel
(nbclient, the kernel of the agent environment, the notebook's folder as the current folder, errors allowed so every
cell reports), and the outputs are written as JSON to the result file the engine passes: the engine merges the
outputs of the requested cells into the notebook through its normal write path (restore point, undo).

Usage:
    python notebook_runner.py <notebook.ipynb> <result.json> <comma-separated 0-based cells> <cell timeout s> [kernel]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def main() -> int:
    notebook_path, result_path = Path(sys.argv[1]), Path(sys.argv[2])
    targets = sorted({int(item) for item in sys.argv[3].split(",") if item.strip()})
    timeout = int(float(sys.argv[4]))
    kernel = sys.argv[5] if len(sys.argv) > 5 and sys.argv[5] else "python3"
    try:
        import nbformat
        from nbclient import NotebookClient
    except Exception as exc:                          # not installed in the agent environment
        result_path.write_text(json.dumps({"ok": False, "missing": "nbclient / nbformat",
                                           "error": f"{type(exc).__name__}: {exc}"}), encoding="utf-8")
        return 0
    if not targets or min(targets) < 0:
        result_path.write_text(json.dumps({"ok": False, "error": "no valid cell to run"}), encoding="utf-8")
        return 0
    notebook = nbformat.read(str(notebook_path), as_version=4)
    last = max(targets)
    if last >= len(notebook.cells):
        result_path.write_text(json.dumps({"ok": False, "error": f"cell {last + 1} does not exist"}), encoding="utf-8")
        return 0
    trimmed = nbformat.v4.new_notebook(metadata=notebook.metadata)
    trimmed.cells = notebook.cells[:last + 1]
    client = NotebookClient(trimmed, timeout=timeout, kernel_name=kernel, allow_errors=True,
                            resources={"metadata": {"path": str(notebook_path.parent)}})
    error = ""
    try:
        client.execute()
    except Exception as exc:                          # kernel missing / dead, a cell over its timeout
        error = f"{type(exc).__name__}: {str(exc)[-1500:]}"
    cells = []
    for index, cell in enumerate(trimmed.cells):
        if cell.get("cell_type") != "code":
            continue
        failures = [output for output in cell.get("outputs", []) if output.get("output_type") == "error"]
        cells.append({"index": index, "execution_count": cell.get("execution_count"),
                      "outputs": [dict(output) for output in cell.get("outputs", [])] if index in targets else [],
                      "error": (f"{failures[0].get('ename', '')}: {failures[0].get('evalue', '')}" if failures else "")})
    result_path.write_text(json.dumps({"ok": not error, "error": error, "cells": cells}, default=str),
                           encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
