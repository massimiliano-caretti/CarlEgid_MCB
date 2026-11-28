"""
Fixtures of the academic agent's tests (tests/test_academic_I199_*.py): a tiny PDF writer (real text layer, Helvetica
not embedded), a CEUR-ART paper, a TeX log, answers of the scholarly APIs, a Zotero database with Zotero's schema.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path


def make_pdf(path: Path, pages: list[str], size: tuple[int, int] = (595, 842), author: str = "") -> Path:
    """A valid PDF with one text line per row of each page (Helvetica, a standard font NOT embedded)."""
    objects: list[bytes] = []
    page_ids = []
    font_id = 3 + 2 * len(pages)
    for number, text in enumerate(pages):
        rows = [r.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") for r in text.splitlines()]
        stream = "BT /F1 11 Tf 72 760 Td 14 TL " + " ".join(f"({row}) Tj T*" for row in rows) + " ET"
        content_id = 3 + 2 * number + 1
        page_ids.append(3 + 2 * number)
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {size[0]} {size[1]}] /Resources << /Font << "
                       f"/F1 {font_id} 0 R >> >> /Contents {content_id} 0 R >>".encode())
        data = stream.encode("latin-1")
        objects.append(b"<< /Length " + str(len(data)).encode() + b" >>\nstream\n" + data + b"\nendstream")
    body = [b"<< /Type /Catalog /Pages 2 0 R >>",
            f"<< /Type /Pages /Kids [{' '.join(f'{i} 0 R' for i in page_ids)}] /Count {len(pages)} >>".encode(),
            *objects, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    info_id = None
    if author:
        body.append(f"<< /Author ({author}) >>".encode())
        info_id = len(body)
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, obj in enumerate(body, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(body) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
    trailer = f"<< /Size {len(body) + 1} /Root 1 0 R" + (f" /Info {info_id} 0 R" if info_id else "") + " >>"
    out += f"trailer\n{trailer}\nstartxref\n{xref}\n%%EOF\n".encode()
    path.write_bytes(bytes(out))
    return path


CEUR_PAPER = r"""\documentclass{ceurart}
\sloppy
\begin{document}
\copyrightyear{2026}
\copyrightclause{Copyright for this paper by its authors.
  Use permitted under Creative Commons License Attribution 4.0
  International (CC BY 4.0).}
\conference{Workshop on Testing, October 12--14, 2026, Bologna, Italy}
\title{Sheaf layers for message passing}
\author[1]{Ada Rossi}[email=ada@example.org]
\address[1]{University of Somewhere}
\begin{abstract}
We study sheaf layers for message passing on graphs and report their accuracy on three benchmarks.
\end{abstract}
\begin{keywords}
  sheaves \sep graphs
\end{keywords}
\maketitle
\section{Introduction}\label{sec:intro}
Graph networks are popular \cite{kipf2017,ghost2099}. See Section~\ref{sec:method} and Table~\ref{tab:missing}.
\input{method}
\section{Results}
Our model reaches 87.3\% accuracy, against 84.12 for the baseline, with 3 layers and 0.05 learning rate in 2026.
The loss is 0.4312 after training. % 99.9 in a comment is ignored
\begin{table}[t]
\begin{tabular}{lr}
Model & Acc \\
Ours & 87.30 \\
\end{tabular}
\end{table}
\includegraphics{figs/missing_plot}
TODO: add the ablation.
\section*{Declaration on Generative AI}
The author(s) have not employed any Generative AI tools.
\bibliography{refs}
\end{document}
"""

METHOD = r"""\section{Method}\label{sec:method}
We follow \citet{kipf2017} with sheaf diffusion.
"""

REFS = r"""@article{kipf2017,
  author = {Kipf, Thomas N. and Welling, Max},
  title = {Semi-Supervised Classification with Graph Convolutional Networks},
  journal = {ICLR},
  year = {2017}
}
@misc{unused2020, title = {Never cited}, year = {2020}}
"""


def write_ceur_project(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "main.tex").write_text(CEUR_PAPER, encoding="utf-8")
    (folder / "method.tex").write_text(METHOD, encoding="utf-8")
    (folder / "refs.bib").write_text(REFS, encoding="utf-8")
    return folder / "main.tex"


# A pdflatex log: a wrapped line (79 columns), boxes, undefined references, an error with its line
LOG = (
    "This is LuaHBTeX, Version 1.17.0\n"
    "(./main.tex\n"
    "LaTeX Warning: Citation `ghost2099' on page 1 undefined on input line 21.\n"
    "\n"
    "LaTeX Warning: Reference `tab:missing' on page 1 undefined on input line 21.\n"
    "\n"
    "Overfull \\hbox (12.34567pt too wide) in paragraph at lines 24--25\n"
    "[]\\TU/lmr/m/n/10 Our model reaches\n"
    "\n"
    "Overfull \\hbox (0.2pt too wide) in paragraph at lines 30--30\n"
    "Underfull \\hbox (badness 10000) in paragraph at lines 31--31\n"
    "(./method.tex)\n"
    "! LaTeX Error: File `figs/missing_plot' not found.\n"
    "\n"
    "l.33 \\includegraphics{figs/missing_plot}\n"
    "LaTeX Warning: Label `sec:intro' multiply defined.\n"
    "LaTeX Warning: There were undefined references.\n"
    "Package rerunfilecheck Warning: File `main.out' has changed. Rerun to get outlines right\n"
)

PDFFONTS = """name                                 type              encoding         emb sub uni object ID
------------------------------------ ----------------- ---------------- --- --- --- ---------
ABCDEF+LMRoman10-Regular             Type 1            Builtin          yes yes yes      4  0
Helvetica                            Type 1            Standard         no  no  no       5  0
[none]                               Type 3            Custom           yes no  no       6  0
"""

PDFIMAGES = """page   num  type   width height color comp bpc  enc interp  object ID x-ppi y-ppi size ratio
--------------------------------------------------------------------------------------------
   1     0 image     640   480  rgb     3   8  jpeg   no         9  0    96    96 40.2K 4.5%
   1     1 smask     640   480  gray    1   8  image  no         9  0    96    96 1.2K 0.4%
   2     2 image    2400  1800  rgb     3   8  jpeg   no        12  0   600   600  300K 2.3%
"""

ARXIV_ATOM = b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
  <entry>
    <id>http://arxiv.org/abs/1706.03762v7</id>
    <published>2017-06-12T17:57:34Z</published>
    <title>Attention Is All
      You Need</title>
    <author><name>Ashish Vaswani</name></author>
    <author><name>Noam Shazeer</name></author>
    <arxiv:doi>10.48550/arXiv.1706.03762</arxiv:doi>
  </entry>
</feed>"""

OPENALEX_WORK = {
    "id": "https://openalex.org/W2626778328", "display_name": "Attention Is All You Need", "publication_year": 2017,
    "doi": "https://doi.org/10.48550/arxiv.1706.03762", "cited_by_count": 100000, "is_retracted": False,
    "ids": {"pmid": ""}, "primary_location": {"source": {"display_name": "arXiv (Cornell University)"}},
    "authorships": [{"author": {"display_name": "Ashish Vaswani"}}, {"author": {"display_name": "Noam Shazeer"}}],
    "referenced_works": ["https://openalex.org/W1", "https://openalex.org/W2"],
    "locations": [{"landing_page_url": "https://arxiv.org/abs/1706.03762"}],
}

CROSSREF_RETRACTED = {
    "DOI": "10.1000/retracted.1", "title": ["A study that was retracted"], "author": [{"given": "Ann", "family": "Lee"}],
    "container-title": ["Journal of Tests"], "published": {"date-parts": [[2015, 3]]},
    "is-referenced-by-count": 12, "URL": "https://doi.org/10.1000/retracted.1",
    "updated-by": [{"type": "retraction", "DOI": "10.1000/notice.1", "label": "Retraction"}],
}

CROSSREF_KIPF = {
    "DOI": "10.1000/kipf", "title": ["Semi-Supervised Classification with Graph Convolutional Networks"],
    "author": [{"given": "Thomas N.", "family": "Kipf"}, {"given": "Max", "family": "Welling"}],
    "container-title": ["ICLR"], "issued": {"date-parts": [[2017]]}, "is-referenced-by-count": 30000,
}

WIKICFP_PAGE = """<table><tr bgcolor="#f6f6f6">
<td rowspan="2" align="left"><a href="/cfp/servlet/event.showcfp?eventid=123&amp;copyownerid=1">ECAI 2026</a></td>
<td align="left" colspan="3">European Conference on Artificial Intelligence</td>
</tr>
<tr bgcolor="#f6f6f6">
<td align="left">Oct 19, 2026 - Oct 24, 2026</td>
<td align="left">Santiago de Compostela, Spain</td>
<td align="left">Apr 15, 2026</td>
</tr></table>"""


def make_zotero_db(path: Path) -> Path:
    """A zotero.sqlite with the tables CarlEgid reads (Zotero 7 names), two items, one trashed, one note."""
    con = sqlite3.connect(path)
    con.executescript("""
    CREATE TABLE itemTypes (itemTypeID INTEGER PRIMARY KEY, typeName TEXT);
    CREATE TABLE items (itemID INTEGER PRIMARY KEY, itemTypeID INT, key TEXT);
    CREATE TABLE fieldsCombined (fieldID INTEGER PRIMARY KEY, fieldName TEXT);
    CREATE TABLE itemDataValues (valueID INTEGER PRIMARY KEY, value TEXT);
    CREATE TABLE itemData (itemID INT, fieldID INT, valueID INT);
    CREATE TABLE creators (creatorID INTEGER PRIMARY KEY, firstName TEXT, lastName TEXT);
    CREATE TABLE creatorTypes (creatorTypeID INTEGER PRIMARY KEY, creatorType TEXT);
    CREATE TABLE itemCreators (itemID INT, creatorID INT, creatorTypeID INT, orderIndex INT);
    CREATE TABLE deletedItems (itemID INTEGER PRIMARY KEY);
    CREATE TABLE collections (collectionID INTEGER PRIMARY KEY, collectionName TEXT, key TEXT);
    CREATE TABLE collectionItems (collectionID INT, itemID INT, orderIndex INT);
    INSERT INTO itemTypes VALUES (1, 'journalArticle'), (2, 'note'), (3, 'conferencePaper');
    INSERT INTO items VALUES (10, 1, 'AAAA1111'), (11, 3, 'BBBB2222'), (12, 2, 'NOTE0001'), (13, 1, 'TRASH001');
    INSERT INTO fieldsCombined VALUES (1, 'title'), (2, 'date'), (3, 'DOI'), (4, 'publicationTitle'), (5, 'pages'),
                                      (6, 'extra'), (7, 'proceedingsTitle');
    INSERT INTO itemDataValues VALUES (1, 'Graph attention networks'), (2, '2018-02-01'), (3, '10.1000/gat'),
        (4, 'Journal of Graphs'), (5, '1-15'), (6, 'Citation Key: velickovic2018gat'), (7, 'Sheaf diffusion'),
        (8, '2022'), (9, 'Proceedings of NeurIPS'), (10, 'Deleted paper');
    INSERT INTO itemData VALUES (10, 1, 1), (10, 2, 2), (10, 3, 3), (10, 4, 4), (10, 5, 5), (10, 6, 6),
                                (11, 1, 7), (11, 2, 8), (11, 7, 9), (13, 1, 10);
    INSERT INTO creators VALUES (1, 'Petar', 'Velickovic'), (2, 'Cristian', 'Bodnar');
    INSERT INTO creatorTypes VALUES (1, 'author'), (2, 'editor');
    INSERT INTO itemCreators VALUES (10, 1, 1, 0), (11, 2, 1, 0);
    INSERT INTO deletedItems VALUES (13);
    INSERT INTO collections VALUES (1, 'Thesis', 'COLL0001');
    INSERT INTO collectionItems VALUES (1, 11, 0);
    """)
    con.commit()
    con.close()
    return path
