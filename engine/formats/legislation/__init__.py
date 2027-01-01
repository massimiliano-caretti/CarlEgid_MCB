"""
Legislation XML: Akoma Ntoso (OASIS LegalDocML) and NIR / Normattiva, read into one model.

  model.py     LegalDocument / Unit / Reference: articles, paragraphs and points with numbers, headings, text,
               references and validity; the FRBR work / expression and the versions; the readable view
  parse.py     the readers (both formats recognised by their root element, safe XML parsing)
  compare.py   article-level comparison of two versions of the same law, with a word-level diff

Used by inspect_file / summarize_document, the legislation tool (engine/tools/formats/legislation.py), the upload
descriptions (legislation.describe_attachments) and the knowledge index (one section per article).
Laws are public texts: reading one does not mark the chat as confidential.
"""

from engine.formats.legislation.compare import compare_versions, render_comparison
from engine.formats.legislation.model import LegalDocument, render_view, short_description
from engine.formats.legislation.parse import LegislationError, is_legislation_file, parse_legislation, read_legislation

__all__ = ["LegalDocument", "LegislationError", "compare_versions", "is_legislation_file", "parse_legislation",
           "read_legislation", "render_comparison", "render_view", "short_description"]
