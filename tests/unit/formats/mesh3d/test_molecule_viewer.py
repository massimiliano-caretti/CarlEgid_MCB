"""
Molecules in the web 3D viewer (engine/formats/mesh3d/molecule.py, GET /api/files/{id}/model.glb, the viewer's
"Open in 3D viewer" button; I181, the chemistry row of docs/AGENT_REVIEW_2026-10-10.md):

  - readers: XYZ (symbols and atomic numbers), MDL molfile V2000 and V3000, SDF (the first record, the others
    counted), PDB (element columns or the atom-name convention, the first alternate location, the first MODEL,
    CONECT bonds kept even when long), Tripos MOL2 (element from the SYBYL type);
  - bonds by covalent radii equal to an all-pairs check on 3,000 random atoms (the cell grid misses nothing);
  - refusals: an XYZ point cloud without the count line, a binary .pdb, too many atoms;
  - the GLB: one part per element ("C (2)") with its Jmol colour, 1 Angstrom stored as 1e-3, display_unit "Å";
  - the route: the chat's owner gets the GLB of an uploaded .xyz, a guest 404;
  - the viewer (node): sizes in Å, the atom count, the button's file names.
"""

from __future__ import annotations

import json
import shutil
import struct
import subprocess
from pathlib import Path

import numpy as np
import pytest

from engine.formats.mesh3d import molecule as mol
from tests.unit.formats.mesh3d.test_viewer3d_interface import run_node

ETHANOL_XYZ = """9
ethanol
C    -0.0007    -0.0005     0.0000
C     1.5147    -0.0005     0.0000
O     1.9897     1.3426     0.0000
H    -0.3881     1.0257     0.0000
H    -0.3863    -0.5164     0.8889
H    -0.3863    -0.5164    -0.8889
H     1.8889    -0.5228     0.8869
H     1.8889    -0.5228    -0.8869
H     2.9497     1.3186     0.0000
"""

WATER_V2000 = """water
  hand written

  3  2  0  0  0  0  0  0  0  0999 V2000
    0.0000    0.0000    0.1173 O   0  0  0  0  0  0  0  0  0  0  0  0
    0.0000    0.7572   -0.4692 H   0  0  0  0  0  0  0  0  0  0  0  0
    0.0000   -0.7572   -0.4692 H   0  0  0  0  0  0  0  0  0  0  0  0
  1  2  1  0
  1  3  1  0
M  END
"""

AMMONIA_V3000 = """ammonia
  hand written

  0  0  0     0  0            999 V3000
M  V30 BEGIN CTAB
M  V30 COUNTS 4 3 0 0 0
M  V30 BEGIN ATOM
M  V30 1 N 0.0000 0.0000 0.1162 0
M  V30 2 H 0.0000 0.9397 -0.2711 0
M  V30 3 H 0.8138 -0.4699 -0.2711 0
M  V30 4 H -0.8138 -0.4699 -0.2711 0
M  V30 END ATOM
M  V30 BEGIN BOND
M  V30 1 1 1 2
M  V30 2 1 1 3
M  V30 3 1 1 4
M  V30 END BOND
M  V30 END CTAB
M  END
"""


def pdb_atom(serial, name, residue, x, y, z, element="", record="ATOM  ", alt=" "):
    line = (f"{record}{serial:5d} {name:<4}{alt}{residue:>3} A   1    {x:8.3f}{y:8.3f}{z:8.3f}  1.00  0.00"
            f"          {element:>2}")
    return line if element else line[:54]


def write(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def bonds_of(molecule) -> list[list[int]]:
    return molecule["bonds"].tolist()


# --------------------------------------------------------------------------- #
# Readers
# --------------------------------------------------------------------------- #

def test_xyz_ethanol_bonds_from_covalent_radii(tmp_path):
    molecule = mol.read_molecule(write(tmp_path, "ethanol.xyz", ETHANOL_XYZ))
    assert molecule["format"] == "XYZ" and molecule["symbols"] == ["C", "C", "O"] + ["H"] * 6
    assert bonds_of(molecule) == [[0, 1], [0, 3], [0, 4], [0, 5], [1, 2], [1, 6], [1, 7], [2, 8]]
    # Atomic numbers instead of symbols read the same
    numbered = ETHANOL_XYZ.replace("\nC ", "\n6 ").replace("\nO ", "\n8 ").replace("\nH ", "\n1 ")
    assert mol.read_molecule(write(tmp_path, "z.xyz", numbered))["symbols"] == molecule["symbols"]


def test_molfile_v2000_v3000_and_sdf(tmp_path):
    water = mol.read_molecule(write(tmp_path, "water.mol", WATER_V2000))
    assert water["format"] == "MOL" and water["symbols"] == ["O", "H", "H"] and bonds_of(water) == [[0, 1], [0, 2]]
    ammonia = mol.read_molecule(write(tmp_path, "nh3.mol", AMMONIA_V3000))
    assert ammonia["format"] == "MOL V3000" and ammonia["symbols"] == ["N", "H", "H", "H"]
    assert bonds_of(ammonia) == [[0, 1], [0, 2], [0, 3]]
    both = mol.read_molecule(write(tmp_path, "two.sdf", WATER_V2000 + "$$$$\n" + AMMONIA_V3000 + "$$$$\n"))
    assert both["symbols"] == ["O", "H", "H"] and both["notes"] == ["first of 2 records"]


def test_pdb_elements_altloc_models_and_conect(tmp_path):
    lines = [
        pdb_atom(1, " N", "GLY", 0.0, 0.0, 0.0, "N"),
        pdb_atom(2, " CA", "GLY", 1.458, 0.0, 0.0, "C"),
        pdb_atom(3, " CA", "GLY", 1.458, 0.5, 0.0, "C", alt="B"),          # second alternate location: skipped
        pdb_atom(4, "FE", "HEM", 9.0, 0.0, 0.0, "FE", record="HETATM"),
        pdb_atom(5, " O", "HOH", 20.0, 0.0, 0.0, "O", record="HETATM"),
        "CONECT    4    5",                                               # 11 Angstrom: only the file says so
        "ENDMDL",
        pdb_atom(6, " N", "GLY", 50.0, 0.0, 0.0, "N"),                    # the second MODEL: not read
    ]
    molecule = mol.read_molecule(write(tmp_path, "small.pdb", "\n".join(lines) + "\n"))
    assert molecule["format"] == "PDB" and molecule["symbols"] == ["N", "C", "Fe", "O"]
    assert bonds_of(molecule) == [[0, 1], [2, 3]] and molecule["file_bonds"] == 1
    # An old file without the element columns: the atom-name convention (" CA " carbon, "FE  " iron, "1HB " H)
    old = [pdb_atom(1, " CA", "GLY", 0, 0, 0), pdb_atom(2, "FE", "HEM", 5, 0, 0, record="HETATM"),
           pdb_atom(3, "1HB", "ALA", 0, 1.09, 0)]
    assert mol.read_molecule(write(tmp_path, "old.pdb", "\n".join(old) + "\n"))["symbols"] == ["C", "Fe", "H"]


def test_mol2_types_and_first_molecule(tmp_path):
    text = ("@<TRIPOS>MOLECULE\nwater\n 3 2\nSMALL\nNO_CHARGES\n\n@<TRIPOS>ATOM\n"
            "      1 OW   0.0000  0.0000  0.1173 O.3  1 HOH 0\n"
            "      2 HW1  0.0000  0.7572 -0.4692 H    1 HOH 0\n"
            "      3 HW2  0.0000 -0.7572 -0.4692 H    1 HOH 0\n"
            "@<TRIPOS>BOND\n     1 1 2 1\n     2 1 3 1\n"
            "@<TRIPOS>MOLECULE\nsecond\n 1 0\n@<TRIPOS>ATOM\n      1 C1 9 9 9 C.3 1 X 0\n")
    molecule = mol.read_molecule(write(tmp_path, "water.mol2", text))
    assert molecule["format"] == "MOL2" and molecule["symbols"] == ["O", "H", "H"]
    assert bonds_of(molecule) == [[0, 1], [0, 2]]


def test_grid_bonds_equal_all_pairs():
    rng = np.random.default_rng(7)
    n = 3000
    xyz = rng.uniform(0.0, 30.0, (n, 3))
    symbols = list(rng.choice(["C", "N", "O", "H", "S", "Fe"], n))
    radii = np.asarray([mol.COVALENT[s] for s in symbols])
    distance = np.linalg.norm(xyz[:, None, :] - xyz[None, :, :], axis=2)
    close = (distance > mol.MIN_BOND) & (distance <= radii[:, None] + radii[None, :] + mol.BOND_TOLERANCE)
    i, j = np.nonzero(np.triu(close, 1))
    expected = list(zip(i.tolist(), j.tolist()))
    assert expected and mol.guess_bonds(symbols, xyz) == expected


@pytest.mark.parametrize("name, data, words", [
    ("cloud.xyz", b"0.1 0.2 0.3\n1.0 2.0 3.0\n", "first line must be the atom count"),
    ("debug.pdb", b"Microsoft C/C++ MSF 7.00\r\n\x1aDS\x00\x00\x00", "binary file"),
    ("short.xyz", b"5\ncomment\nC 0 0 0\n", "5 atoms announced"),
])
def test_refusals(tmp_path, name, data, words):
    path = tmp_path / name
    path.write_bytes(data)
    with pytest.raises(mol.MoleculeError, match=words):
        mol.read_molecule(path)


def test_atom_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(mol, "MAX_ATOMS", 5)
    with pytest.raises(mol.MoleculeError, match="up to 5"):
        mol.read_molecule(write(tmp_path, "ethanol.xyz", ETHANOL_XYZ))


# --------------------------------------------------------------------------- #
# GLB
# --------------------------------------------------------------------------- #

def glb_document(data: bytes) -> dict:
    assert data[:4] == b"glTF"
    length = struct.unpack_from("<I", data, 12)[0]
    return json.loads(data[20:20 + length])


def test_glb_parts_colours_and_units(tmp_path):
    document = glb_document(mol.molecule_glb_bytes(write(tmp_path, "ethanol.xyz", ETHANOL_XYZ)))
    assert [node["name"] for node in document["nodes"]] == ["C (2)", "H (6)", "O (1)"]
    colours = {m["name"]: m["pbrMetallicRoughness"]["baseColorFactor"] for m in document["materials"]}
    assert colours["O (1)"][:3] == pytest.approx([1.0, 13 / 255, 13 / 255], abs=1e-3)
    assert document["asset"]["extras"] == {"units_known": True, "display_unit": "Å", "source_format": "XYZ",
                                           "atoms": 9, "bonds": 8, "notes": []}
    # 1 Angstrom = 1e-3: ethanol spans about 3.3 Angstrom along x plus the two end atoms' balls
    low = np.min([a["min"] for a in document["accessors"] if "min" in a], axis=0)
    high = np.max([a["max"] for a in document["accessors"] if "max" in a], axis=0)
    assert 3.3e-3 < (high - low)[0] < 4.0e-3


# --------------------------------------------------------------------------- #
# Route and viewer
# --------------------------------------------------------------------------- #

@pytest.fixture()
def client(isolated_settings):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as test_client:
        yield test_client


def test_route_serves_an_uploaded_molecule(client):
    response = client.post("/api/auth/register", json={"username": "anna", "password": "segreta123-test-passphrase",
                                                       "display_name": "anna"})
    owner = {"Authorization": f"Bearer {response.json()['token']}"}
    chat = client.post("/api/conversations", json={}, headers=owner).json()
    info = client.post("/api/files/upload", data={"conversation_id": chat["id"]},
                       files={"file": ("ethanol.xyz", ETHANOL_XYZ.encode())}, headers=owner).json()
    response = client.get(f"/api/files/{info['id']}/model.glb", headers=owner)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "model/gltf-binary"
    assert glb_document(response.content)["asset"]["extras"]["atoms"] == 9
    assert client.get(f"/api/files/{info['id']}/model.glb").status_code == 404        # a guest: nothing revealed
    cloud = client.post("/api/files/upload", data={"conversation_id": chat["id"]},
                        files={"file": ("cloud.xyz", b"0.1 0.2 0.3\n")}, headers=owner).json()
    refused = client.get(f"/api/files/{cloud['id']}/model.glb", headers=owner)
    assert refused.status_code == 400 and "atom count" in refused.text


@pytest.mark.skipif(shutil.which("node") is None, reason="node not available")
def test_viewer_reads_angstrom_and_atoms(tmp_path):
    path = tmp_path / "ethanol.glb"
    path.write_bytes(mol.molecule_glb_bytes(write(tmp_path, "ethanol.xyz", ETHANOL_XYZ)))
    js = (Path(__file__).resolve().parents[4] / "interface" / "js").as_uri()
    script = f"""
import {{ readFileSync }} from "node:fs";
const m = await import("{js}/utils/mesh3d.js");
const b = readFileSync({json.dumps(str(path))});
const scene = m.prepareScene(m.parseGLB(b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength)));
console.log(JSON.stringify({{ unit: scene.lengthUnit, atoms: scene.atoms, size: m.formatSize(scene.bounds, scene.lengthUnit),
  parts: scene.parts.map((p) => p.name), x: scene.bounds.max[0] - scene.bounds.min[0] }}));
process.exit(0);
"""
    result = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    out = json.loads(result.stdout.strip().splitlines()[-1])
    assert out["unit"] == "Å" and out["atoms"] == 9 and out["size"].endswith(" Å")
    assert out["parts"] == ["C (2)", "H (6)", "O (1)"] and 3.3 < out["x"] < 4.0
    names = run_node("""
const v = await import("__JS__/components/model3d_viewer.js");
console.log(JSON.stringify(["a.PDB", "b.xyz", "c.sdf", "d.mol2", "e.mol", "f.stl", "g.txt", "h.cif"].map(v.isMeshFileName)));
""", with_dom=True)
    assert names == [True, True, True, True, True, True, False, False]
