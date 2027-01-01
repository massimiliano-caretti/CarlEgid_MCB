"""
CAD and electronics files, read and written with the standard library + Pillow (KiCad, CAD programs optional).

  sexpr.py         located S-expressions (KiCad 6+ files): byte-preserving edits, bounded parsing
  kicad.py         KiCad schematics, boards, symbol libraries, footprints, projects; legacy KiCad 5 detection
  kicad_lib.py     verifiable symbol sources for new schematics (templates, .kicad_sym, KiCad's libraries)
  kicad_write.py   edits of a copy, new schematics, BOM / netlist exports
  kicad_render.py  PNG previews of schematics and boards
  gerber.py        Gerber RS-274X layers and Excellon drill files, board size, PNG previews
  dxf.py           DXF drawings (entities, layers, blocks, units, extents, outline check, PNG / SVG previews);
                   DWG detected only (not supported yet: export it as DXF)
  dxf_write.py     DXF R12 / R2000 ASCII for laser cutting and CNC, with the closed-outline check
  sh3d/            Sweet Home 3D homes (.sh3d): levels, rooms with areas, walls, doors / windows, furniture, plan
                   PNG / SVG (Home.xml only; files saved before 5.3 are told to be re-saved)
  render.py        the plotting helpers (PNG with Pillow)

The tool layer is engine/tools/formats/cad.py (inspect_cad for inspect_file / summarize_document, edit_kicad,
create_kicad_schematic, create_dxf).
"""

from pathlib import Path


def cad_kind(path: Path) -> str | None:
    """'kicad', 'gerber', 'dxf' (also DWG, detected only), 'sh3d' or None: whether engine/formats/cad handles the file."""
    from engine.formats.cad.dxf import is_dxf_file
    from engine.formats.cad.gerber import is_gerber_file
    from engine.formats.cad.kicad import is_kicad_file
    from engine.formats.cad.sh3d import is_sh3d_file

    path = Path(path)
    if is_sh3d_file(path):
        return "sh3d"
    if is_kicad_file(path):
        return "kicad"
    if is_gerber_file(path):
        return "gerber"
    if is_dxf_file(path):
        return "dxf"
    return None


def is_cad_file(path: Path) -> bool:
    return cad_kind(path) is not None


__all__ = ["cad_kind", "is_cad_file"]
