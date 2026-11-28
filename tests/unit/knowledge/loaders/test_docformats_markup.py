"""
Document formats, text-like group (engine/knowledge/loaders/markup.py): reStructuredText, AsciiDoc, Org, LaTeX,
subtitles (SRT, VTT, ASS, SBV, LRC) with their timestamps, man pages, MHTML; all through the registry.
"""

from __future__ import annotations

from email.message import EmailMessage
from pathlib import Path

from engine.knowledge.loaders import documents as loaders
from engine.knowledge.loaders.documents import load_document_full
from engine.knowledge.loaders.markup import latex_plain


def write(path: Path, text: str, encoding: str = "utf-8") -> Path:
    path.write_text(text, encoding=encoding)
    return path


def test_registry_routes_the_text_like_formats():
    names = {suffix: loaders.extractor_for(Path(f"a{suffix}")).name for suffix in
             (".rst", ".adoc", ".org", ".tex", ".srt", ".vtt", ".ass", ".1", ".man", ".mht", ".xhtml", ".jsonl", ".yaml",
              ".toml", ".xml", ".json", ".bib")}
    assert names[".rst"] == "rst" and names[".adoc"] == "asciidoc" and names[".org"] == "org" and names[".tex"] == "latex"
    assert names[".srt"] == names[".vtt"] == names[".ass"] == "subtitles" and names[".1"] == names[".man"] == "man"
    assert names[".mht"] == "mhtml" and names[".xhtml"] == "html"
    # data formats stay plain text (already supported)
    assert {names[s] for s in (".jsonl", ".yaml", ".toml", ".xml", ".json", ".bib")} == {"text"}


def test_rst_headings_by_adornment_order(tmp_path):
    path = write(tmp_path / "guide.rst", "=====\nGuide\n=====\n\nIntro text.\n\nInstall\n-------\n\npip it.\n\n"
                                          "Linux\n~~~~~\n\napt it.\n\nUsage\n-------\n\nRun it.\n")
    document = load_document_full(path)
    assert document.extractor == "rst" and document.title == "Guide"
    locations = [section.location for section in document.sections]
    assert any(location.endswith("Guide > Install > Linux") for location in locations)
    assert any(location.endswith("Guide > Usage") for location in locations)
    assert "-------" not in "".join(section.text for section in document.sections)


def test_asciidoc_and_org_headings_and_metadata(tmp_path):
    adoc = load_document_full(write(tmp_path / "book.adoc", "= The Book\n:author: Ada\n:revdate: 2024-02-03\n\nPreface.\n\n"
                                                              "== Chapter One\n\nBody one.\n\n=== Detail\n\nDeep.\n"))
    assert adoc.title == "The Book" and adoc.author == "Ada" and adoc.date == "2024-02-03"
    assert any(s.location.endswith("The Book > Chapter One > Detail") for s in adoc.sections)
    org = load_document_full(write(tmp_path / "notes.org", "#+TITLE: Garden\n#+AUTHOR: Bo\n* TODO Plants   :green:\nRoses.\n"
                                                             "** Water\nTwice.\n#+BEGIN_SRC sh\n* not a heading\n#+END_SRC\n"))
    assert org.title == "Garden" and org.author == "Bo" and org.extractor == "org"
    assert any(s.location.endswith("Plants > Water") for s in org.sections)
    assert "* not a heading" in "\n".join(s.text for s in org.sections)


LATEX = r"""\documentclass{article}
\usepackage{amsmath}
\title{On \emph{Gardens}}
\author{Ada Lovelace}
\date{2023-04-05}
\begin{document}
\maketitle
\section{Introduction}\label{sec:intro}
Roses are \textbf{red} % a comment that must vanish
and violets\footnote{Usually.} are blue~\cite{knuth84}.
\begin{itemize}
\item first point
\item second point
\end{itemize}
\subsection*{Data}
\begin{tabular}{|l|c|}
Plant & Month \\
\end{tabular}
\begin{tikzpicture}\draw (0,0) -- (1,1);\end{tikzpicture}
See Section~\ref{sec:intro} and \href{https://example.org}{the site}.
\end{document}
"""


def test_latex_commands_stripped_into_readable_text_with_headings(tmp_path):
    document = load_document_full(write(tmp_path / "paper.tex", LATEX))
    text = "\n".join(section.text for section in document.sections)
    assert document.extractor == "latex" and document.title == "On Gardens" and document.author == "Ada Lovelace"
    assert document.date == "2023-04-05"
    assert any(s.location.endswith("Introduction > Data") for s in document.sections)
    assert "Roses are red" in text and "(note: Usually.)" in text and "[knuth84]" in text
    assert "- first point" in text and "- second point" in text and "the site (https://example.org)" in text
    assert "a comment" not in text and "\\" not in text and "usepackage" not in text and "draw" not in text
    assert "|l|c|" not in text and "Plant & Month" in text and "[sec:intro]" in text
    assert latex_plain(r"\textit{nested \textbf{bold}} 50\% off") == "nested bold 50% off"


def test_subtitles_keep_their_timestamps(tmp_path):
    srt = load_document_full(write(tmp_path / "film.srt", "1\n00:00:01,000 --> 00:00:03,500\n<i>Hello</i> there\n\n"
                                                            "2\n01:02:03,000 --> 01:02:05,000\n{\\an8}General Kenobi\n"))
    assert srt.extractor == "subtitles"
    assert srt.sections[0].text == "[00:00:01] Hello there\n[01:02:03] General Kenobi"
    assert srt.sections[0].location == "00:00:01-01:02:03"
    vtt = load_document_full(write(tmp_path / "talk.vtt", "WEBVTT\n\nNOTE a comment\n\nintro\n00:05.000 --> 00:07.000 align:start\n"
                                                            "<v Anna>Welcome all\n\n00:01:10.000 --> 00:01:12.000\nNext <c.loud>part</c>\n"))
    assert vtt.sections[0].text == "[00:00:05] Anna: Welcome all\n[00:01:10] Next part"
    ass = load_document_full(write(tmp_path / "anime.ass", "[Script Info]\nTitle: Episode 1\n\n[Events]\n"
                                                             "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
                                                             "Dialogue: 0,0:00:02.00,0:00:04.00,Default,Rei,0,0,0,,{\\i1}Hi,{\\i0} you\\Nthere\n"))
    assert ass.title == "Episode 1" and ass.sections[0].text == "[00:00:02] Rei: Hi, you there"
    lrc = load_document_full(write(tmp_path / "song.lrc", "[ti:Song]\n[00:12.00]First line\n[01:02.50]Second line\n"))
    assert lrc.title == "Song" and lrc.sections[0].text == "[00:00:12] First line\n[00:01:02] Second line"
    sbv = load_document_full(write(tmp_path / "clip.sbv", "0:00:01.000,0:00:02.000\nOne\n\n0:00:03.000,0:00:04.000\nTwo\n"))
    assert sbv.sections[0].text == "[00:00:01] One\n[00:00:03] Two"
    latin = load_document_full(write(tmp_path / "old.srt", "1\n00:00:01,000 --> 00:00:02,000\nCaffè\n", encoding="cp1252"))
    assert "Caffè" in latin.sections[0].text


MAN_PAGE = r""".\" Manual page for grow
.TH GROW 1 2022-07-01 "garden 1.0" "User Commands"
.SH NAME
grow \- make plants \fBgrow\fR faster
.SH SYNOPSIS
.B grow
[\fIOPTIONS\fR] \fIplant\fR
.SH OPTIONS
.TP
.BR \-w ", " \-\-water
water the plant \(em twice
.de XX
.. never shown
..
.SS Exit status
Zero on success.
"""


def test_man_page_roff_translated(tmp_path):
    document = load_document_full(write(tmp_path / "grow.1", MAN_PAGE))
    text = "\n".join(section.text for section in document.sections)
    assert document.extractor == "man" and document.title == "GROW(1)" and document.date == "2022-07-01"
    assert "grow - make plants grow faster" in text and "[OPTIONS] plant" in text
    assert "-w, --water" in text and "water the plant — twice" in text and "never shown" not in text
    assert any(s.location.endswith("OPTIONS > Exit status") for s in document.sections)
    assert "\\f" not in text


def test_mhtml_page(tmp_path):
    message = EmailMessage()
    message["Subject"] = "Saved page"
    message.set_content("<html><head><title>Recipe</title></head><body><p>Mix flour.</p><script>x()</script></body></html>",
                        subtype="html")
    path = tmp_path / "page.mht"
    path.write_bytes(bytes(message))
    document = load_document_full(path)
    assert document.extractor == "mhtml" and document.title == "Recipe"
    assert "Mix flour." in document.sections[0].text and "x()" not in document.sections[0].text


def test_numbered_files_are_man_pages_only_when_they_are_roff(tmp_path):
    """A rotated log (app.log.1) is not a man page and is not indexed as a document; a real page still is."""
    log = write(tmp_path / "app.log.1", "2026-10-08 12:00:01 INFO started\n2026-10-08 12:00:02 ERROR boom\n")
    assert loaders.extractor_for(log) is None and not loaders.is_supported_document(log)
    page = write(tmp_path / "grow.1", MAN_PAGE)
    assert loaders.extractor_for(page).name == "man"
    assert loaders.extractor_for(Path("a.1")).name == "man"          # by name only when the file is not there
