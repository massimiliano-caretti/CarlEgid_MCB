"""
The analysis helper of the Bioinformatics agent (engine/sandbox/helpers/bioinformatics_engine.py) run for real in the
agent's Python (skipped when no Python with Biopython, pandas, matplotlib, gseapy, scanpy and biotite is found):
the operations no test ran before (agent review I181: "untested singlecell / enrichment / structure_compare / tree /
plasmid / volcano"), each on a small input whose answer is known: a tree's leaves, a plasmid's length and features,
the hypergeometric p-value of an over-representation computed here with math.comb, a rigid motion with RMSD 0 and a
displaced atom checked by an independent Kabsch superposition, two planted cell populations found as two clusters
with their planted marker genes. Files are always new files in the outputs folder.
"""

from __future__ import annotations

import json
import math
import os
import subprocess
from pathlib import Path

import pytest

from tests.unit.domains.science.bioinformatics.test_bioinformatics_engine import GENBANK

np = pytest.importorskip("numpy")
HELPER = Path(__file__).resolve().parents[5] / "engine" / "sandbox" / "helpers" / "bioinformatics_engine.py"
MODULES = ("Bio", "pandas", "matplotlib", "gseapy", "scanpy", "anndata", "biotite")


def _agent_python() -> str | None:
    for candidate in (os.environ.get("CARLEGID_AGENT_PYTHON"),
                      str(Path.home() / "miniforge3" / "envs" / "chatbot_agent" / "bin" / "python")):
        if candidate and Path(candidate).exists() and subprocess.run(
                [candidate, "-c", "import " + ", ".join(MODULES)], capture_output=True, timeout=180).returncode == 0:
            return candidate
    return None


AGENT_PY = _agent_python()
pytestmark = pytest.mark.skipif(AGENT_PY is None, reason="no Python with " + ", ".join(MODULES))


def _call(operation: str, args: dict, outputs: Path, seed: int = 0) -> dict:
    request = {"operation": operation, "args": args, "outputs": str(outputs), "seed": seed}
    run = subprocess.run([AGENT_PY, "-I", str(HELPER), json.dumps(request)], capture_output=True, text=True,
                         timeout=600)
    line = [x for x in run.stdout.splitlines() if x.startswith("CARLEGID_BIO_RESULT ")]
    assert line, run.stdout[-800:] + run.stderr[-1500:]
    return json.loads(line[-1].split(" ", 1)[1])


def _new_files(answer: dict, outputs: Path) -> list[Path]:
    files = [Path(f) for f in answer["files"]]
    assert files and all(f.is_file() and f.parent == outputs for f in files)
    return files


def test_tree_from_an_alignment_and_drawn_again(tmp_path):
    outputs = tmp_path / "outputs"
    alignment = tmp_path / "aln.fasta"
    alignment.write_text(">a\nACGTACGTAC\n>b\nACGTACGTAA\n>c\nACGTTCGTAA\n>d\nTCGTTCGAAA\n", encoding="utf-8")
    built = _call("tree", {"path": str(alignment), "method": "upgma"}, outputs)
    assert built["ok"] and built["result"]["method"] == "UPGMA" and built["result"]["leaves"] == 4
    assert any("hypotheses" in note for note in built["notes"])
    newick, picture = _new_files(built, outputs)
    assert newick.suffix == ".nwk" and picture.suffix == ".png"
    assert sorted(name for name in "abcd" if name in newick.read_text(encoding="utf-8")) == list("abcd")
    drawn = _call("tree_draw", {"path": str(newick)}, outputs)
    assert drawn["ok"] and drawn["result"] == {"leaves": 4}
    assert _new_files(drawn, outputs)[0] != picture                       # a second picture, never over the first


def test_plasmid_map_of_a_genbank_record(tmp_path):
    outputs = tmp_path / "outputs"
    record = tmp_path / "ptest.gb"
    record.write_text(GENBANK, encoding="utf-8")
    drawn = _call("plasmid_map", {"path": str(record)}, outputs)
    assert drawn["ok"] and drawn["result"]["length"] == 150 and drawn["result"]["topology"] == "circular"
    assert drawn["result"]["features_drawn"] >= 1 and _new_files(drawn, outputs)[0].suffix == ".png"


def test_volcano_of_a_results_table(tmp_path):
    outputs = tmp_path / "outputs"
    table = tmp_path / "de.csv"
    table.write_text("gene,log2FoldChange,padj\ng1,2.5,0.001\ng2,-3,0.01\ng3,0.2,0.9\ng4,1.5,0.2\n", encoding="utf-8")
    drawn = _call("volcano", {"path": str(table)}, outputs)
    assert drawn["ok"] and drawn["result"] == {"rows": 4} and _new_files(drawn, outputs)[0].name == "volcano.png"
    wrong = _call("volcano", {"path": str(table), "padj_column": "fdr"}, outputs)
    assert not wrong["ok"] and "fdr" in wrong["error"]


def test_enrichment_offline_with_the_hypergeometric_p_value(tmp_path):
    outputs = tmp_path / "outputs"
    gmt = tmp_path / "sets.gmt"
    gmt.write_text("SET_A\tdesc\t" + "\t".join(f"G{i}" for i in range(1, 21)) + "\n"
                   "SET_B\tdesc\t" + "\t".join(f"G{i}" for i in range(21, 61)) + "\n", encoding="utf-8")
    answer = _call("enrichment", {"genes": [f"G{i}" for i in range(1, 11)], "gene_sets": [str(gmt)],
                                  "background": [f"G{i}" for i in range(1, 201)]}, outputs)
    assert answer["ok"] and answer["result"]["gene_sets"] == ["sets.gmt"]
    top = answer["result"]["top"][0]
    # 10 genes drawn from 200, all 10 in the 20 of SET_A: P(X >= 10) = C(20, 10) / C(200, 10)
    assert top["Term"] == "SET_A" and top["Overlap"] == "10/20"
    assert top["P-value"] == pytest.approx(math.comb(20, 10) / math.comb(200, 10), rel=1e-6)
    assert _new_files(answer, outputs)[0].suffix == ".csv"
    online = _call("enrichment", {"genes": ["G1"], "gene_sets": ["KEGG_2021_Human"]}, outputs)
    assert not online["ok"] and "OFFLINE on local .gmt files only" in online["error"]


def _pdb(path: Path, coords) -> None:
    lines = ["ATOM  %5d  CA  ALA A%4d    %8.3f%8.3f%8.3f  1.00  0.00           C" % (i, i, x, y, z)
             for i, (x, y, z) in enumerate(coords, start=1)]
    path.write_text("\n".join(lines + ["END"]) + "\n", encoding="utf-8")


def _kabsch_rmsd(a, b) -> float:
    a, b = a - a.mean(axis=0), b - b.mean(axis=0)
    u, _s, vt = np.linalg.svd(b.T @ a)
    d = np.sign(np.linalg.det(u @ vt))
    rotation = u @ np.diag([1, 1, d]) @ vt
    return float(np.sqrt(((b @ rotation - a) ** 2).sum(axis=1).mean()))


def test_structure_rmsd_after_superposition(tmp_path):
    outputs = tmp_path / "outputs"
    atoms = np.array([[0, 0, 0], [3.8, 0, 0], [3.8, 3.8, 0], [0, 3.8, 1.0], [1.0, 2.0, 3.0]])
    angle = 0.7
    turn = np.array([[np.cos(angle), -np.sin(angle), 0], [np.sin(angle), np.cos(angle), 0], [0, 0, 1]])
    _pdb(tmp_path / "a.pdb", atoms)
    _pdb(tmp_path / "moved.pdb", atoms @ turn.T + [5, -2, 1])
    same = _call("structure_compare", {"path_a": str(tmp_path / "a.pdb"), "path_b": str(tmp_path / "moved.pdb")},
                 outputs)
    assert same["ok"] and same["result"]["rmsd_angstrom"] == 0.0 and same["result"]["atoms_used"] == 5
    bent = atoms.copy()
    bent[4] += [0, 0, 1.0]
    _pdb(tmp_path / "bent.pdb", bent @ turn.T)
    other = _call("structure_compare", {"path_a": str(tmp_path / "a.pdb"), "path_b": str(tmp_path / "bent.pdb")},
                  outputs)
    assert other["ok"] and other["result"]["rmsd_angstrom"] == pytest.approx(_kabsch_rmsd(atoms, bent), abs=1e-3)
    assert 0 < other["result"]["rmsd_angstrom"] < 1 and other["files"] == []


PLANTED = """
import sys
import anndata, numpy as np, scipy.sparse as sparse
rng = np.random.default_rng(0)
counts = rng.poisson(1.0, size=(200, 300)).astype(np.float32)
counts[:100, :30] += rng.poisson(8, size=(100, 30))          # population 1 expresses G0..G29
counts[100:, 30:60] += rng.poisson(8, size=(100, 30))        # population 2 expresses G30..G59
cells = anndata.AnnData(X=sparse.csr_matrix(counts))
cells.var_names = [f"G{i}" for i in range(300)]
cells.obs_names = [f"c{i}" for i in range(200)]
cells.write_h5ad(sys.argv[1])
"""


def test_single_cell_finds_the_two_planted_populations(tmp_path):
    outputs = tmp_path / "outputs"
    source = tmp_path / "cells.h5ad"
    subprocess.run([AGENT_PY, "-I", "-c", PLANTED, str(source)], check=True, capture_output=True, timeout=300)
    answer = _call("singlecell", {"path": str(source), "min_genes": 10, "n_top_genes": 100, "resolution": 0.3},
                   outputs, seed=1)
    result = answer["result"]
    assert answer["ok"] and result["cells_in"] == 200 and result["seed"] == 1
    assert sorted(result["clusters"].values()) == [100, 100]
    planted = sorted(sorted(int(name[1:]) // 30 for name in markers) for markers in result["top_markers"].values())
    assert planted == [[0] * 5, [1] * 5]
    assert {f.suffix for f in _new_files(answer, outputs)} == {".csv", ".png", ".h5ad"}
    assert any("NOT computed" in note for note in answer["notes"])
