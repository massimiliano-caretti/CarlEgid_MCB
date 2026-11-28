"""
Macromolecular structures (plain or compressed): PDB (fixed columns) and PDBx / mmCIF (STAR syntax), read in one
bounded pass:

  entry id, title, classification, experimental method, resolution (X-ray, EM), models, atoms, chains with their
  polymer residues (first residues as one-letter codes), waters, ligands (hetero groups that are not water or
  common ions are listed apart) and the hetero group names when the file gives them (HETNAM / _chem_comp.name)

mmCIF data rows are split by a small tokenizer ('quoted', "quoted", bare words; multi-line ;text; fields skipped).
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.scientific_files.textio import Budget, BoundedReader, decode, human_bytes

WATERS = {"HOH", "WAT", "DOD", "H2O", "DIS"}
IONS = {"NA", "CL", "K", "MG", "CA", "ZN", "MN", "FE", "FE2", "CU", "CU1", "NI", "CO", "CD", "IOD", "BR", "SO4",
        "PO4", "NO3", "ACT", "EDO", "GOL", "PEG", "DMS", "FMT"}
THREE_TO_ONE = {"ALA": "A", "ARG": "R", "ASN": "N", "ASP": "D", "CYS": "C", "GLN": "Q", "GLU": "E", "GLY": "G",
                "HIS": "H", "ILE": "I", "LEU": "L", "LYS": "K", "MET": "M", "PHE": "F", "PRO": "P", "SER": "S",
                "THR": "T", "TRP": "W", "TYR": "Y", "VAL": "V", "SEC": "U", "PYL": "O", "MSE": "M",
                "DA": "A", "DC": "C", "DG": "G", "DT": "T", "A": "A", "C": "C", "G": "G", "U": "U"}
TOKEN = re.compile(r"'(?:[^']|'(?=\S))*'(?=\s|$)|\"(?:[^\"]|\"(?=\S))*\"(?=\s|$)|\S+")
SHOWN_SEQUENCE = 60


@dataclass
class Structure:
    fmt: str
    entry: str = ""
    title: str = ""
    classification: str = ""
    methods: list[str] = field(default_factory=list)
    resolution: str = ""
    models: set = field(default_factory=set)
    atoms: int = 0
    hetero_atoms: int = 0
    residues: dict = field(default_factory=lambda: defaultdict(dict))     # chain -> {(seq, icode): name}
    hetero: dict = field(default_factory=lambda: defaultdict(set))        # name -> {(chain, seq)}
    het_names: dict = field(default_factory=dict)
    stopped: str = ""
    first_model: str = ""

    def atom(self, record: str, model: str, chain: str, seq: str, icode: str, name: str) -> None:
        model = model or "1"
        self.models.add(model)
        self.first_model = self.first_model or model
        if model != self.first_model:
            return                                     # residues and ligands are counted on the first model
        if (record == "HETATM" and name not in THREE_TO_ONE) or name in WATERS:
            self.hetero_atoms += 1
            self.hetero[name].add((chain, seq, icode))
        else:
            self.atoms += 1
            self.residues[chain].setdefault((seq, icode), name)


def _clean(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        value = value[1:-1]
    return value


def read_pdb(path: Path, budget: Budget) -> Structure:
    structure = Structure("PDB")
    model = "1"
    title: list[str] = []
    with BoundedReader(path) as reader:
        for number, raw in enumerate(reader.lines()):
            line = decode(raw)
            record = line[:6].strip()
            if record in ("ATOM", "HETATM"):
                structure.atom(record, model, line[21:22].strip(), line[22:26].strip(), line[26:27].strip(),
                               line[17:20].strip())
            elif record == "MODEL":
                model = line[10:14].strip() or str(len(structure.models) + 1)
            elif record == "HEADER":
                structure.classification = line[10:50].strip()
                structure.entry = line[62:66].strip()
            elif record == "TITLE":
                title.append(line[10:80].strip())
            elif record == "EXPDTA":
                structure.methods = [m.strip() for m in line[10:79].split(";") if m.strip()]
            elif record == "REMARK" and line[7:10].strip() == "2" and "RESOLUTION" in line:
                match = re.search(r"(\d+\.\d+)\s*ANGSTROM", line)
                structure.resolution = f"{match.group(1)} Å" if match else line[11:].strip()
            elif record == "HETNAM":
                code = line[11:14].strip()
                structure.het_names[code] = (structure.het_names.get(code, "") + " " + line[15:70].strip()).strip()
            if number % 4096 == 0 and budget.spent(reader.read_bytes, structure.atoms):
                break
    structure.title = " ".join(title)
    structure.stopped = budget.stopped
    return structure


def _tokens(line: str) -> list[str]:
    return [_clean(t) for t in TOKEN.findall(line)]


def read_mmcif(path: Path, budget: Budget) -> Structure:
    structure = Structure("mmCIF")
    items: dict[str, str] = {}
    loop_keys: list[str] = []
    collecting = False                                    # just after loop_: the "_category.key" lines are columns
    pending_key = ""
    row: list[str] = []

    def flush() -> None:
        nonlocal row
        while loop_keys and len(row) >= len(loop_keys):
            _loop_row(structure, loop_keys, row[:len(loop_keys)])
            row = row[len(loop_keys):]

    with BoundedReader(path) as reader:
        lines = (decode(raw) for raw in reader.lines())
        for count, line in enumerate(lines, 1):
            if count % 4096 == 0 and budget.spent(reader.read_bytes, structure.atoms):
                break
            if line.startswith(";"):                           # a multi-line text field
                text = [line[1:]]
                for inner in lines:
                    if inner.startswith(";"):
                        break
                    text.append(inner)
                value = " ".join(t.strip() for t in text).strip()
                collecting = False
                if pending_key:
                    items[pending_key], pending_key = value, ""
                elif loop_keys:
                    row.append(value)
                    flush()
                continue
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if stripped == "loop_":
                collecting, loop_keys, row = True, [], []
                continue
            if stripped.startswith("_"):
                if collecting:
                    loop_keys.append(stripped.split()[0])
                    continue
                loop_keys = []                                 # an item after a loop ends the loop
                parts = stripped.split(None, 1)
                if len(parts) == 2:
                    items[parts[0]], pending_key = _clean(parts[1]), ""
                else:
                    pending_key = parts[0]
                continue
            collecting = False
            if stripped.startswith("data_"):
                structure.entry = structure.entry or stripped[5:]
                loop_keys = []
                continue
            if pending_key:
                items[pending_key], pending_key = _clean(stripped), ""
                continue
            if loop_keys:
                row += _tokens(stripped)
                flush()
    structure.entry = items.get("_entry.id", structure.entry)
    structure.title = items.get("_struct.title", "")
    structure.classification = items.get("_struct_keywords.pdbx_keywords", "")
    method = items.get("_exptl.method", "")
    if method and not structure.methods:
        structure.methods = [method]
    for key in ("_refine.ls_d_res_high", "_reflns.d_resolution_high", "_em_3d_reconstruction.resolution"):
        value = items.get(key, "")
        if value and value not in (".", "?"):
            structure.resolution = f"{value} Å"
            break
    structure.stopped = budget.stopped
    return structure


def _loop_row(structure: Structure, keys: list[str], values: list[str]) -> None:
    category = keys[0].split(".", 1)[0]
    row = dict(zip(keys, values))
    if category == "_atom_site":
        name = row.get("_atom_site.auth_comp_id") or row.get("_atom_site.label_comp_id", "?")
        chain = row.get("_atom_site.auth_asym_id") or row.get("_atom_site.label_asym_id", "?")
        seq = row.get("_atom_site.auth_seq_id") or row.get("_atom_site.label_seq_id", "?")
        icode = row.get("_atom_site.pdbx_PDB_ins_code", "?")
        structure.atom(row.get("_atom_site.group_PDB", "ATOM"), row.get("_atom_site.pdbx_PDB_model_num", "1"),
                       chain, seq, "" if icode in ("?", ".") else icode, name)
    elif category == "_exptl":
        method = row.get("_exptl.method", "")
        if method and method not in structure.methods:
            structure.methods.append(method)
    elif category == "_chem_comp":
        code, name = row.get("_chem_comp.id", ""), row.get("_chem_comp.name", "")
        if code and name and name not in ("?", "."):
            structure.het_names[code] = name


def read_structure(path: Path, budget: Budget) -> Structure:
    name = path.name.lower()
    for codec in (".gz", ".bgz", ".bz2", ".xz"):
        if name.endswith(codec):
            name = name[:-len(codec)]
    return read_pdb(path, budget) if name.endswith((".pdb", ".ent")) else read_mmcif(path, budget)


def _ligands(structure: Structure) -> tuple[list[str], int, list[str]]:
    ligands, ions = [], []
    waters = sum(len(v) for k, v in structure.hetero.items() if k in WATERS)
    for name, copies in sorted(structure.hetero.items(), key=lambda item: -len(item[1])):
        if name in WATERS:
            continue
        label = name + (f" ({structure.het_names[name][:60]})" if structure.het_names.get(name) else "")
        label += f" x{len(copies)}" if len(copies) > 1 else ""
        (ions if name in IONS else ligands).append(label)
    return ligands, waters, ions


def describe(path: Path, budget: Budget) -> str:
    s = read_structure(path, budget)
    lines = [f"{s.fmt} structure file {path.name} ({human_bytes(path.stat().st_size)})"
             + (f": entry {s.entry}" if s.entry else "")]
    if s.title:
        lines.append(f"Title: {s.title[:300]}")
    if s.classification:
        lines.append(f"Classification: {s.classification[:120]}")
    lines.append(f"Method: {', '.join(s.methods) or 'not stated'}; resolution: {s.resolution or 'not stated'}")
    lines.append(f"Models: {len(s.models) or 1}; atoms (first model): {s.atoms:,} polymer, {s.hetero_atoms:,} hetero")
    chains = []
    for chain, residues in list(s.residues.items())[:30]:
        letters = "".join(THREE_TO_ONE.get(name, "X") for _, name in sorted(
            residues.items(), key=lambda item: (_number(item[0][0]), item[0][1])))
        kind = "nucleic acid" if residues and all(n in ("DA", "DC", "DG", "DT", "A", "C", "G", "U") for n in
                                                  residues.values()) else "protein"
        shown = letters[:SHOWN_SEQUENCE] + ("..." if len(letters) > SHOWN_SEQUENCE else "")
        chains.append(f"  chain {chain or '-'}: {len(residues):,} residues ({kind}) {shown}")
    lines.append(f"Chains: {len(s.residues)}")
    lines += chains
    ligands, waters, ions = _ligands(s)
    lines.append(f"Ligands: {', '.join(ligands[:30]) or 'none'}")
    if ions:
        lines.append(f"Ions / additives: {', '.join(ions[:20])}")
    lines.append(f"Waters: {waters:,}")
    if s.stopped:
        lines.append(f"(Read partially: {s.stopped})")
    return "\n".join(lines)


def _number(text: str) -> int:
    try:
        return int(text)
    except ValueError:
        return 0


def short_description(path: Path, budget: Budget) -> str:
    s = read_structure(path, budget)
    ligands, _, _ = _ligands(s)
    residues = sum(len(r) for r in s.residues.values())
    text = f"{s.fmt}{(' ' + s.entry) if s.entry else ''}: {', '.join(s.methods) or 'method not stated'}"
    if s.resolution:
        text += f" {s.resolution}"
    text += f", {len(s.residues)} chains, {residues:,} residues"
    if ligands:
        text += f", ligands {', '.join(x.split(' ')[0] for x in ligands[:5])}"
    return text
