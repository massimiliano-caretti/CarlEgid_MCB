"""
Fritzing files (fritzing.org): reading and writing with the standard library + Pillow (Fritzing itself is optional).

  xmlsafe.py   a located XML tree (byte offsets of every element) with the DTD / entity / size refusals
  parts.py     part definitions (.fzp: connectors, buses, views) and the local parts library (fritzing-parts)
  sketch.py    sketches (.fzz zip / .fz) and parts (.fzp / .fzpz): BOM, netlist per view (union-find through
               wires, buses, net labels), differences between views, checks, descriptions, exports
  diagram.py   a PNG connection diagram (parts as boxes, nets as lines): not Fritzing's drawing
  writer.py    byte-preserving edits, new sketches from verifiable parts only, BOM CSV / netlist exports

The tool layer is engine/tools/formats/fritzing.py (edit_fritzing, create_fritzing, and the reading used by inspect_file
and summarize_document).
"""

from engine.formats.fritzing.sketch import FRITZING_SUFFIXES, is_fritzing_file
from engine.formats.fritzing.xmlsafe import FritzingError

__all__ = ["FRITZING_SUFFIXES", "FritzingError", "is_fritzing_file"]
