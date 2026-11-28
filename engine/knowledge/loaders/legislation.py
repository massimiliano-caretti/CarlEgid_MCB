"""
Laws in Akoma Ntoso / Normattiva (NIR) XML for search and the knowledge index (engine/formats/legislation): one section per
article ("Art. 2-bis - Heading" with its paragraphs and points), so "which article sets the fine" finds that article;
the header (title, versions) is a section of its own.
"""

from __future__ import annotations

from pathlib import Path

from engine.knowledge.loaders.documents import LoadedDocument, Section


def load_legislation_document(path: Path) -> LoadedDocument:
    from engine.formats.legislation import read_legislation
    from engine.formats.legislation.model import unit_lines, header_lines

    document = read_legislation(path)
    sections = [Section("\n".join(header_lines(document)), "header")]
    for article in document.articles():
        lines: list[str] = []
        unit_lines(article, 0, lines)
        sections.append(Section("\n".join(lines), article.num or article.eid or "article"))
    if len(sections) == 1:
        from engine.formats.legislation import render_view

        sections.append(Section(render_view(document), "text"))
    return LoadedDocument(sections, title=document.title[:120], date=document.version_date or document.date,
                          extractor="legislation")
