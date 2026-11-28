"""
Logic of the "Academic Research & Publishing" domain agent (engine/domains/science/academic/agent.py; the tools are in
engine/domains/science/academic/tools/). Everything here is computed by code and unit-testable alone:

  bibliography   BibTeX / BibLaTeX, RIS, CSL-JSON and EndNote XML read and written; cleaning (DOI, pages, required
                 fields, duplicates by DOI / arXiv id / title)
  scholarly      literature search on arXiv, Semantic Scholar, OpenAlex, Crossref, DBLP and PubMed, deduplicated;
                 the snowball (references / cited-by); a reference verified against Crossref / OpenAlex / arXiv
                 (a reference with no record is NOT FOUND, never invented), retractions flagged
  zotero         the user's Zotero library: the local API, Better BibTeX, or zotero.sqlite read-only when Zotero is
                 closed
  latex          the .tex sources and the .log of a compilation: citations, labels, overfull boxes and undefined
                 references with their line; the venue rules checked on the source and on the PDF
  evidence       text per page of the sources, quotes verified against it (the review matrix), the claim check (every
                 number of the paper traced to a table, a log or a data file) and the overlap with the user's own
                 earlier texts
  review         self-review forms with the facts of the paper measured, reviewer comments split into points for the
                 response letter
  venues         the rules and checklists of the venues (CEUR-ART, IEEEtran, ACM acmart, Springer LNCS, Elsevier,
                 arXiv), the deadlines in Anywhere-on-Earth time and their .ics calendar
  figures        LaTeX tables from data files, figure scripts kept next to the paper
"""
