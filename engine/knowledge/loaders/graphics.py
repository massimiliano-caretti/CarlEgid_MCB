"""
SVG drawings for search and the knowledge index (engine/formats/graphics/svg/): one section with the drawing in words —
size, title, description, layers, fonts — and the text it shows, so "the poster with the opening hours" finds it.
The file is parsed as untrusted XML (entity declarations refused, .svgz inflated with a cap); nothing is drawn.
"""

from __future__ import annotations

from pathlib import Path

from engine.knowledge.loaders.documents import LoadedDocument, Section


def load_svg_document(path: Path) -> LoadedDocument:
    from engine.formats.graphics.svg import describe, read_svg

    info = read_svg(path)
    return LoadedDocument([Section(describe(path, info), "drawing")], title=info.title, extractor="svg")
