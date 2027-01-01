"""
Diagram files for search and the knowledge index (engine/formats/diagrams): draw.io (.drawio / .dio, every page, compressed
or not), Mermaid (.mmd / .mermaid), PlantUML (.puml / .plantuml / .pu / .iuml / .wsd), Graphviz (.gv).

Each page becomes a section with its structure in words (kind, groups, nodes with their labels, edges, messages:
engine/formats/diagrams/formats.describe), so "which diagram has the payment service" finds it; a text syntax also keeps
its source lines. Graphviz .dot is left to the Word-template reader (the extension is shared); inspect_file and
create_diagram read a DOT .dot by its content.
"""

from __future__ import annotations

from pathlib import Path

from engine.knowledge.loaders.documents import LINES_PER_TEXT_SECTION, LoadedDocument, Section


def load_diagram_document(path: Path) -> LoadedDocument:
    from engine.formats.diagrams.formats import describe, read_file

    fmt, graphs = read_file(path)
    sections = []
    for number, graph in enumerate(graphs, 1):
        page = graph.attrs.get("page", "") if len(graphs) > 1 else ""
        sections.append(Section(describe(graph, fmt, page), f"page {number}" if len(graphs) > 1 else "diagram"))
    if fmt != "drawio":
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        for start in range(0, len(lines), LINES_PER_TEXT_SECTION):
            piece = "\n".join(lines[start:start + LINES_PER_TEXT_SECTION])
            if piece.strip():
                sections.append(Section(piece, f"lines {start + 1}-{min(start + LINES_PER_TEXT_SECTION, len(lines))}"))
    title = next((g.title for g in graphs if g.title), "")
    return LoadedDocument(sections, title=title, extractor="diagram")
