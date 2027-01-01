"""
Sweet Home 3D homes (.sh3d), read with the standard library, drawn with Pillow (PNG) and as SVG text.

A .sh3d is a zip: "Home.xml" (the home as XML, written since Sweet Home 3D 5.3; DTD SweetHome3D.dtd, lengths in cm,
angles in radians, Y pointing down), "Home" (the same home as a serialised Java object), "ContentDigests" and
numbered entries (textures, icons, 3D models). The description reads only Home.xml (the 3D view also the models and
textures it draws, in memory, each capped); a file without it was saved before 5.3 and is
answered with "re-save it in Sweet Home 3D" (Java objects are never deserialised).

  model.py     levels, walls (straight and round), rooms, pieces, compass; shoelace area, point in polygon
  read.py      the archive within the budget, Home.xml parsed with entity declarations refused
  describe.py  the summary (arch_read) and its text (inspect_file), the one-line upload description
  openings.py  doors vs windows, their plan symbols, the wall and room side each sits in (compass north)
  render.py    the floor plan as PNG and SVG, one panel per level, names inside the pieces, a legend
  scene3d.py   the home in 3D as one GLB for the web viewer (walls3d.py: walls with door / window holes, floors;
               furniture3d.py + obj.py: the pieces' own OBJ models from the archive, placed as Sweet Home 3D does)
  edit.py      explicit edits (move / rotate / resize / colour / add / remove pieces, rooms, walls) spliced into
               Home.xml (xml_splice.py: only the touched bytes change); save.py writes them as a NEW
               "<name> (CarlEgid n).sh3d" beside the original, which is only read (tool: sh3d_edit)

Recognised by the .sh3d extension, or by content: a zip whose entries include Home.xml, or Home with ContentDigests.
"""

from __future__ import annotations

import zipfile
from pathlib import Path

from engine.formats.cad.sh3d.describe import describe_home, short_description, summary
from engine.formats.cad.sh3d.model import Home
from engine.formats.cad.sh3d.read import MAX_FILE_BYTES, OLD_VERSION, OldSh3dFile, Sh3dError, read_home
from engine.formats.cad.sh3d.render import render_png, render_svg

SUFFIX = ".sh3d"
SNIFFED_SUFFIXES = ("", ".zip")       # other zips (.docx, .kmz...) are never opened to look for a home


def _looks_like_home(path: Path) -> bool:
    try:
        with open(path, "rb") as handle:
            if handle.read(2) != b"PK":
                return False
        with zipfile.ZipFile(path) as archive:
            names = set(archive.namelist()[:5000])
    except (OSError, zipfile.BadZipFile, ValueError):
        return False
    return "Home.xml" in names or {"Home", "ContentDigests"} <= names


def is_sh3d_file(path: Path) -> bool:
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == SUFFIX:
        return True
    return suffix in SNIFFED_SUFFIXES and path.is_file() and _looks_like_home(path)


__all__ = ["Home", "MAX_FILE_BYTES", "OLD_VERSION", "OldSh3dFile", "Sh3dError", "describe_home", "is_sh3d_file",
           "read_home", "render_png", "render_svg", "short_description", "summary"]
