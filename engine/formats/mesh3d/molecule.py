"""
Molecule files as a ball-and-stick GLB for the web 3D viewer (interface/js/components/model3d_viewer.js; GET
/api/files/{id}/model.glb). numpy only: no RDKit, no Open Babel, no JavaScript library.

Read (the first structure of the file; untrusted text, bounded):
  XYZ     atom count, comment, "El x y z" lines (an atomic number for El allowed); a point cloud without the count
          line is refused
  PDB     ATOM / HETATM records of the first MODEL (.pdb / .ent), the element from columns 77-78 or, in old files,
          from the atom name (columns 13-16, the PDB convention: a blank or digit in column 13 = a one-letter
          element); the first alternate location only; CONECT records add their bonds
  MOL     MDL molfile V2000 (fixed columns) and V3000 (M  V30 ATOM / BOND blocks); .sdf: its first record
  MOL2    Tripos @<TRIPOS>ATOM (the element before the dot of the SYBYL type) and @<TRIPOS>BOND
Bonds: the file's bonds, plus every pair closer than the sum of the covalent radii (Cordero et al. 2008) + 0.45
Angstrom and farther than 0.4 (the usual rule of molecular viewers), found on a grid of cells (no n x n matrix).

Mesh: one sphere per atom (radius half the covalent radius, at least 0.2 Angstrom) and two open half-tubes per bond
(their ends hide in the balls), each half coloured like its atom; one part per element ("C (12)": the viewer's part list hides an element with its
bond halves), Jmol colours (hydrogen a light grey, so it shows on a light panel). The GLB keeps 1 Angstrom as 1 mm
of the viewer (1e-3 "metres") and says so in asset.extras (display_unit "Å"): the viewer prints sizes and the grid
in Angstrom. Mesh detail falls with the atom count so a protein stays drawable.
"""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np

from engine.formats.mesh3d import primitives as prim

MAX_ATOMS = 20_000
MAX_TEXT_BYTES = 64 * 1024 * 1024
BOND_TOLERANCE = 0.45                       # Angstrom over the sum of the covalent radii
MIN_BOND = 0.4                              # Angstrom: closer atoms are an overlap, not a bond
BOND_RADIUS = 0.12                          # Angstrom
MOLECULE_SUFFIXES = {".xyz", ".pdb", ".ent", ".mol", ".sdf", ".sd", ".mol2"}

# Covalent radii, Angstrom (Cordero et al., Dalton Trans. 2008, 2832; C sp3, Mn / Fe / Co low spin)
COVALENT = {
    "H": 0.31, "He": 0.28, "Li": 1.28, "Be": 0.96, "B": 0.84, "C": 0.76, "N": 0.71, "O": 0.66, "F": 0.57, "Ne": 0.58,
    "Na": 1.66, "Mg": 1.41, "Al": 1.21, "Si": 1.11, "P": 1.07, "S": 1.05, "Cl": 1.02, "Ar": 1.06, "K": 2.03,
    "Ca": 1.76, "Sc": 1.70, "Ti": 1.60, "V": 1.53, "Cr": 1.39, "Mn": 1.39, "Fe": 1.32, "Co": 1.26, "Ni": 1.24,
    "Cu": 1.32, "Zn": 1.22, "Ga": 1.22, "Ge": 1.20, "As": 1.19, "Se": 1.20, "Br": 1.20, "Kr": 1.16, "Rb": 2.20,
    "Sr": 1.95, "Y": 1.90, "Zr": 1.75, "Nb": 1.64, "Mo": 1.54, "Tc": 1.47, "Ru": 1.46, "Rh": 1.42, "Pd": 1.39,
    "Ag": 1.45, "Cd": 1.44, "In": 1.42, "Sn": 1.39, "Sb": 1.39, "Te": 1.38, "I": 1.39, "Xe": 1.40, "Cs": 2.44,
    "Ba": 2.15, "La": 2.07, "Gd": 1.96, "Hf": 1.75, "Ta": 1.70, "W": 1.62, "Re": 1.51, "Os": 1.44, "Ir": 1.41,
    "Pt": 1.36, "Au": 1.36, "Hg": 1.32, "Tl": 1.45, "Pb": 1.46, "Bi": 1.48, "U": 1.96,
}
# Jmol colours (hex RGB); an element not listed: deep pink, as in Jmol
COLOURS = {
    "H": "E8E8E8", "He": "D9FFFF", "Li": "CC80FF", "Be": "C2FF00", "B": "FFB5B5", "C": "909090", "N": "3050F8",
    "O": "FF0D0D", "F": "90E050", "Ne": "B3E3F5", "Na": "AB5CF2", "Mg": "8AFF00", "Al": "BFA6A6", "Si": "F0C8A0",
    "P": "FF8000", "S": "FFFF30", "Cl": "1FF01F", "Ar": "80D1E3", "K": "8F40D4", "Ca": "3DFF00", "Ti": "BFC2C7",
    "V": "A6A6AB", "Cr": "8A99C7", "Mn": "9C7AC7", "Fe": "E06633", "Co": "F090A0", "Ni": "50D050", "Cu": "C88033",
    "Zn": "7D80B0", "Ga": "C28F8F", "Ge": "668F8F", "As": "BD80E3", "Se": "FFA100", "Br": "A62929", "Kr": "5CB8D1",
    "Rb": "702EB0", "Sr": "00FF00", "Zr": "94E0E0", "Mo": "54B5B5", "Ru": "248F8F", "Rh": "0A7D8C", "Pd": "006985",
    "Ag": "C0C0C0", "Cd": "FFD98F", "Sn": "668080", "Sb": "9E63B5", "Te": "D47A00", "I": "940094", "Xe": "429EB0",
    "Cs": "57178F", "Ba": "00C900", "Gd": "45FFC7", "W": "2194D6", "Pt": "D0D0E0", "Au": "FFD123", "Hg": "B8B8D0",
    "Pb": "575961", "Bi": "9E4FB5", "U": "008FFF",
}
UNKNOWN_COLOUR = "FF1493"
UNKNOWN_RADIUS = 1.50
# Atomic numbers for XYZ files that give Z instead of the symbol (the elements above are enough for these files)
SYMBOLS_BY_Z = {1: "H", 2: "He", 3: "Li", 4: "Be", 5: "B", 6: "C", 7: "N", 8: "O", 9: "F", 10: "Ne", 11: "Na",
                12: "Mg", 13: "Al", 14: "Si", 15: "P", 16: "S", 17: "Cl", 18: "Ar", 19: "K", 20: "Ca", 22: "Ti",
                24: "Cr", 25: "Mn", 26: "Fe", 27: "Co", 28: "Ni", 29: "Cu", 30: "Zn", 33: "As", 34: "Se", 35: "Br",
                44: "Ru", 45: "Rh", 46: "Pd", 47: "Ag", 50: "Sn", 53: "I", 78: "Pt", 79: "Au", 80: "Hg", 82: "Pb"}


class MoleculeError(ValueError):
    """The file is not a molecule this reader understands (the text says why)."""


def is_molecule_file(name: str | Path) -> bool:
    return Path(name).suffix.lower() in MOLECULE_SUFFIXES


def _symbol(text: str) -> str:
    text = re.sub(r"[^A-Za-z0-9]", "", str(text or ""))
    if text.isdigit():
        return SYMBOLS_BY_Z.get(int(text), "")
    letters = re.match(r"[A-Za-z]{1,2}", text)
    if not letters:
        return ""
    word = letters.group(0)
    two = word[0].upper() + word[1:].lower()
    return two if two in COVALENT or len(word) == 1 else (two[0] if two[0] in COVALENT else two)


def _float(text: str, what: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise MoleculeError(f"{what}: {text.strip()[:20]!r} is not a number") from None
    if not np.isfinite(value):
        raise MoleculeError(f"{what}: not a finite number")
    return value


def _check_count(count: int) -> None:
    if count > MAX_ATOMS:
        raise MoleculeError(f"{count:,} atoms: the viewer draws up to {MAX_ATOMS:,}")


# --------------------------------------------------------------------------- #
# Readers: (symbols, coordinates (N, 3) Angstrom, explicit bonds [(i, j)], format)
# --------------------------------------------------------------------------- #

def _read_xyz(lines: list[str]):
    if not lines or not lines[0].strip().isdigit():
        raise MoleculeError("not a chemical XYZ file (the first line must be the atom count)")
    count = int(lines[0].strip())
    _check_count(count)
    if count < 1 or len(lines) < count + 2:
        raise MoleculeError(f"XYZ file: {count} atoms announced, {max(0, len(lines) - 2)} lines found")
    symbols, points = [], []
    for number, line in enumerate(lines[2:count + 2], start=3):
        fields = line.split()
        if len(fields) < 4:
            raise MoleculeError(f"XYZ line {number}: element and three coordinates expected")
        symbols.append(_symbol(fields[0]))
        points.append([_float(f, f"XYZ line {number}") for f in fields[1:4]])
    return symbols, points, [], "XYZ"


def _pdb_element(line: str) -> str:
    element = _symbol(line[76:78]) if len(line) >= 78 else ""
    if element:
        return element
    name = line[12:16]
    if not name.strip():
        return ""
    if name[0] == " " or name[0].isdigit():
        return _symbol(name[1])
    return _symbol(name[:2])


def _read_pdb(lines: list[str]):
    symbols, points, serials, conect = [], [], {}, []
    for line in lines:
        record = line[:6]
        if record.startswith("ENDMDL") and points:
            break
        if record in ("ATOM  ", "HETATM"):
            if len(line) < 54 or line[16] not in (" ", "A", "1"):
                continue
            _check_count(len(points) + 1)
            serial = line[6:11].strip()
            serials.setdefault(serial, len(points))
            symbols.append(_pdb_element(line))
            points.append([_float(line[c:c + 8], "PDB coordinates") for c in (30, 38, 46)])
        elif record == "CONECT":
            fields = [line[c:c + 5].strip() for c in range(6, min(len(line), 31), 5)]
            conect += [(fields[0], other) for other in fields[1:] if other and fields[0]]
    bonds = [(serials[a], serials[b]) for a, b in conect if a in serials and b in serials]
    return symbols, points, bonds, "PDB"


def _read_molfile(lines: list[str]):
    if len(lines) < 4:
        raise MoleculeError("molfile too short")
    counts = lines[3]
    if "V3000" in counts:
        return _read_v3000(lines)
    try:
        atoms, bonds = int(counts[0:3]), int(counts[3:6])
    except ValueError:
        raise MoleculeError("molfile: unreadable counts line") from None
    _check_count(atoms)
    if len(lines) < 4 + atoms + bonds:
        raise MoleculeError("molfile cut short")
    symbols, points = [], []
    for line in lines[4:4 + atoms]:
        fields = line.split()
        if len(fields) < 4:
            raise MoleculeError("molfile: an atom line without coordinates and element")
        points.append([_float(f, "molfile coordinates") for f in fields[:3]])
        symbols.append(_symbol(fields[3]))
    pairs = []
    for line in lines[4 + atoms:4 + atoms + bonds]:
        try:
            a, b = int(line[0:3]), int(line[3:6])
        except ValueError:
            continue
        if 1 <= a <= atoms and 1 <= b <= atoms:
            pairs.append((a - 1, b - 1))
    return symbols, points, pairs, "MOL"


def _read_v3000(lines: list[str]):
    symbols, points, index, pairs, block = [], [], {}, [], ""
    for line in lines:
        if not line.startswith("M  V30 "):
            if line.startswith("M  END"):
                break
            continue
        fields = line[7:].split()
        if fields[:2] == ["BEGIN", "ATOM"] or fields[:2] == ["BEGIN", "BOND"]:
            block = fields[1]
        elif fields[:1] == ["END"]:
            block = ""
        elif block == "ATOM" and len(fields) >= 5:
            _check_count(len(points) + 1)
            index[fields[0]] = len(points)
            symbols.append(_symbol(fields[1]))
            points.append([_float(f, "molfile V3000 coordinates") for f in fields[2:5]])
        elif block == "BOND" and len(fields) >= 4 and fields[2] in index and fields[3] in index:
            pairs.append((index[fields[2]], index[fields[3]]))
    return symbols, points, pairs, "MOL V3000"


def _read_mol2(lines: list[str]):
    symbols, points, index, pairs, block, molecules = [], [], {}, [], "", 0
    for line in lines:
        if line.startswith("@<TRIPOS>"):
            block = line[9:].strip().upper()
            molecules += block == "MOLECULE"
            if molecules > 1:                                  # the first molecule only
                break
            continue
        fields = line.split()
        if block == "ATOM" and len(fields) >= 6:
            _check_count(len(points) + 1)
            index[fields[0]] = len(points)
            points.append([_float(f, "MOL2 coordinates") for f in fields[2:5]])
            symbols.append(_symbol(fields[5].split(".")[0]) or _symbol(fields[1]))
        elif block == "BOND" and len(fields) >= 3 and fields[1] in index and fields[2] in index:
            pairs.append((index[fields[1]], index[fields[2]]))
    return symbols, points, pairs, "MOL2"


def read_molecule(path: Path) -> dict:
    """{"symbols", "points" (N, 3) Angstrom, "bonds" (M, 2) indices, "format", "file_bonds", "notes"}."""
    path = Path(path)
    if path.stat().st_size > MAX_TEXT_BYTES:
        raise MoleculeError(f"{path.name} is larger than {MAX_TEXT_BYTES // 1024 ** 2} MB")
    raw = path.read_bytes()
    if b"\x00" in raw[:4096]:
        raise MoleculeError(f"{path.name} is a binary file, not a molecule (a Palm or debug .pdb?)")
    text = raw.decode("utf-8", errors="replace")
    suffix = path.suffix.lower()
    notes: list[str] = []
    if suffix in (".sdf", ".sd"):
        records = text.count("$$$$")
        text = text.split("$$$$", 1)[0]
        if records > 1:
            notes.append(f"first of {records} records")
    lines = text.splitlines()
    reader = {".xyz": _read_xyz, ".pdb": _read_pdb, ".ent": _read_pdb, ".mol2": _read_mol2}.get(suffix, _read_molfile)
    symbols, points, file_bonds, kind = reader(lines)
    if not points:
        raise MoleculeError(f"{path.name}: no atoms found")
    xyz = np.asarray(points, dtype=np.float64).reshape(-1, 3)
    if np.allclose(xyz[:, 2], 0.0) and len(xyz) > 3:
        notes.append("2D coordinates (all z = 0): a flat drawing")
    guessed = guess_bonds(symbols, xyz)
    every = {tuple(sorted(pair)) for pair in file_bonds if pair[0] != pair[1]} | {tuple(p) for p in guessed}
    bonds = np.asarray(sorted(every), dtype=np.int64).reshape(-1, 2)
    return {"symbols": symbols, "points": xyz, "bonds": bonds, "format": kind, "file_bonds": len(file_bonds),
            "notes": notes}


def guess_bonds(symbols: list[str], xyz: np.ndarray) -> list[tuple[int, int]]:
    """Pairs (i < j) with MIN_BOND < d <= r_i + r_j + BOND_TOLERANCE, from a cell grid (each pair tested once)."""
    n = len(xyz)
    if n < 2:
        return []
    radii = np.asarray([COVALENT.get(s, UNKNOWN_RADIUS) for s in symbols], dtype=np.float64)
    cut = 2 * float(radii.max()) + BOND_TOLERANCE
    cells = np.floor((xyz - xyz.min(axis=0)) / cut).astype(np.int64) + 1
    dims = cells.max(axis=0) + 2
    key = (cells[:, 0] * dims[1] + cells[:, 1]) * dims[2] + cells[:, 2]
    order = np.argsort(key, kind="stable")
    sorted_key = key[order]
    found: list[np.ndarray] = []
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            for dz in (-1, 0, 1):
                neighbour = key + (dx * dims[1] + dy) * dims[2] + dz
                low = np.searchsorted(sorted_key, neighbour, "left")
                counts = np.searchsorted(sorted_key, neighbour, "right") - low
                total = int(counts.sum())
                if not total:
                    continue
                i = np.repeat(np.arange(n), counts)
                within = np.arange(total) - np.repeat(np.cumsum(counts) - counts, counts)
                j = order[np.repeat(low, counts) + within]
                keep = i < j
                i, j = i[keep], j[keep]
                distance = np.linalg.norm(xyz[i] - xyz[j], axis=1)
                bonded = (distance > MIN_BOND) & (distance <= radii[i] + radii[j] + BOND_TOLERANCE)
                found.append(np.stack([i[bonded], j[bonded]], axis=1))
    pairs = np.unique(np.concatenate(found), axis=0) if found else np.zeros((0, 2), dtype=np.int64)
    return [(int(a), int(b)) for a, b in pairs]


# --------------------------------------------------------------------------- #
# Mesh and GLB
# --------------------------------------------------------------------------- #

def _rgba(symbol: str) -> tuple[float, float, float, float]:
    code = COLOURS.get(symbol, UNKNOWN_COLOUR)
    return (int(code[0:2], 16) / 255, int(code[2:4], 16) / 255, int(code[4:6], 16) / 255, 1.0)


def _detail(atoms: int) -> tuple[int, int]:
    """Segments of the spheres and of the bond cylinders: fewer as the atoms grow (a protein stays drawable)."""
    if atoms <= 300:
        return 20, 12
    if atoms <= 3000:
        return 12, 8
    return 6, 5


def _spheres(centres: np.ndarray, radius: float, segments: int) -> tuple[np.ndarray, np.ndarray]:
    vertices, faces = prim.sphere(1.0, segments)
    points = centres[:, None, :] + radius * vertices[None, :, :]
    offsets = (np.arange(len(centres)) * len(vertices))[:, None, None]
    return points.reshape(-1, 3), (faces[None, :, :] + offsets).reshape(-1, 3)


def _tube(segments: int) -> tuple[np.ndarray, np.ndarray]:
    """An open unit tube along Z from -0.5 to 0.5: its ends sit inside the atoms' balls, so no caps are drawn."""
    angles = np.linspace(0.0, 2 * np.pi, segments, endpoint=False)
    ring = np.stack([np.cos(angles), np.sin(angles)], axis=1)
    vertices = np.concatenate([np.hstack([ring, np.full((segments, 1), z)]) for z in (-0.5, 0.5)])
    i = np.arange(segments)
    j = (i + 1) % segments
    faces = np.concatenate([np.stack([i, j, j + segments], axis=1), np.stack([i, j + segments, i + segments], axis=1)])
    return vertices, faces


def _cylinders(starts: np.ndarray, ends: np.ndarray, radius: float, segments: int) -> tuple[np.ndarray, np.ndarray]:
    """Tubes from each start to its end (the unit template turned onto the axis)."""
    vertices, faces = _tube(segments)
    axis = ends - starts
    length = np.linalg.norm(axis, axis=1)
    w = axis / length[:, None]
    helper = np.where(np.abs(w[:, :1]) < 0.9, np.array([[1.0, 0.0, 0.0]]), np.array([[0.0, 1.0, 0.0]]))
    u = np.cross(w, helper)
    u /= np.linalg.norm(u, axis=1)[:, None]
    v = np.cross(w, u)
    local = vertices[None, :, :]
    points = ((starts + ends) / 2)[:, None, :] + radius * (local[..., :1] * u[:, None, :] + local[..., 1:2] *
                                                           v[:, None, :]) + local[..., 2:3] * axis[:, None, :]
    offsets = (np.arange(len(starts)) * len(vertices))[:, None, None]
    return points.reshape(-1, 3), (faces[None, :, :] + offsets).reshape(-1, 3)


def molecule_parts(molecule: dict) -> list[tuple[str, np.ndarray, np.ndarray, tuple]]:
    """(name, vertices Angstrom, faces, rgba) per element: its atoms and the halves of their bonds."""
    symbols, xyz, bonds = molecule["symbols"], molecule["points"], molecule["bonds"]
    sphere_segments, bond_segments = _detail(len(xyz))
    labels = np.asarray([s or "?" for s in symbols])
    middle = (xyz[bonds[:, 0]] + xyz[bonds[:, 1]]) / 2 if len(bonds) else np.zeros((0, 3))
    parts = []
    for symbol in sorted(set(labels.tolist()), key=lambda s: (s not in ("C", "H"), s != "C", s)):
        atoms = np.flatnonzero(labels == symbol)
        radius = max(0.2, COVALENT.get(symbol, UNKNOWN_RADIUS) / 2)
        pieces = [_spheres(xyz[atoms], radius, sphere_segments)]          # one radius per element
        halves = []
        if len(bonds):
            for column in (0, 1):
                mine = np.flatnonzero(labels[bonds[:, column]] == symbol)
                halves += [(xyz[bonds[mine, column]], middle[mine])]
            starts = np.concatenate([h[0] for h in halves])
            ends = np.concatenate([h[1] for h in halves])
            long_enough = np.linalg.norm(ends - starts, axis=1) > 1e-6
            if long_enough.any():
                pieces.append(_cylinders(starts[long_enough], ends[long_enough], BOND_RADIUS, bond_segments))
        vertices, faces, base = [], [], 0
        for points, triangles in pieces:
            vertices.append(points)
            faces.append(triangles + base)
            base += len(points)
        parts.append((f"{symbol} ({len(atoms)})", np.concatenate(vertices), np.concatenate(faces), _rgba(symbol)))
    return parts


def molecule_glb_bytes(path: Path) -> bytes:
    """The GLB of a molecule file for the viewer: 1 Angstrom = 1e-3 glTF units, Y up, display_unit "Å"."""
    from engine.formats.mesh3d.scene import pack_glb

    molecule = read_molecule(path)
    entries = []
    for name, points, faces, colour in molecule_parts(molecule):
        scaled = points * 1e-3
        entries.append((name, np.stack([scaled[:, 0], scaled[:, 2], -scaled[:, 1]], axis=-1), faces, colour,
                        np.zeros(3)))
    extras = {"units_known": True, "display_unit": "Å", "source_format": molecule["format"],
              "atoms": int(len(molecule["points"])), "bonds": int(len(molecule["bonds"])),
              "notes": molecule["notes"]}
    return pack_glb(Path(path).stem, entries, "CarlEgid molecule viewer conversion", extras)
