"""
Text-like formats with structure: read with the standard library into sections at their headings.

  reStructuredText (.rst)   titles are lines underlined (and optionally overlined) with punctuation; the level of
                            each adornment is the order in which it first appears (the rule of docutils)
  AsciiDoc (.adoc)          "= Title", "== Section"...; ":author:" / ":revdate:" attributes
  Org (.org)                "* Heading", "** Sub"...; #+TITLE / #+AUTHOR / #+DATE
  LaTeX (.tex .latex .ltx)  the commands are stripped into readable text: \\section and friends become headings,
                            \\item list items, \\emph{x} x, \\footnote{x} "(note: x)", \\cite{k} "[k]"; comments,
                            labels and pictures dropped; \\title / \\author / \\date as metadata
  subtitles                 SRT, WebVTT, ASS/SSA, SBV, LRC: one line per cue with its start time kept
                            ("[00:01:02] text"), sections of SUBTITLE_CUES_PER_SECTION cues located by time range
  man pages (.1-.9 .man)    roff / mdoc requests translated: .TH title, .SH / .SS (.Sh / .Ss) headings, font
                            escapes and glyph names removed, macro definitions skipped
  MHTML (.mht .mhtml)       the web page saved as a MIME message: its HTML part as text

The structured formats are rewritten as Markdown headings and cut by markdown_sections, so every location is
"lines A-B · Heading > Sub" like Markdown files.
"""

from __future__ import annotations

import email
import email.policy
import re
from pathlib import Path

from engine.knowledge.loaders.documents import (HTML_TITLE, LoadedDocument, Section, _decoded_payload, _iso_date,
                                               html_text, markdown_sections)

MAX_TEXT_BYTES = 64 * 1024 * 1024
SUBTITLE_CUES_PER_SECTION = 40


def read_text_guess(path: Path) -> str:
    """Text of a file whose encoding is unknown: BOMs, then UTF-8, then Windows-1252 (old subtitles, man pages)."""
    data = path.read_bytes()[:MAX_TEXT_BYTES]
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def _document(lines: list[str], extractor: str, title: str = "", author: str = "", date: str = "") -> LoadedDocument:
    return LoadedDocument(markdown_sections(lines), title.strip()[:120], _iso_date(date), [], author.strip()[:120], extractor)


# ---------------------------------------------------------------------------
# reStructuredText, AsciiDoc, Org
# ---------------------------------------------------------------------------

RST_ADORNMENT = re.compile(r"^([!-/:-@\[-`{-~])\1{2,}\s*$")


def rst_markdown(text: str) -> tuple[list[str], str]:
    """(lines with Markdown headings, document title) of a reStructuredText source."""
    lines = text.splitlines()
    styles: list[tuple[str, bool]] = []
    result: list[str] = []
    title = ""
    index = 0
    while index < len(lines):
        line = lines[index]
        over = RST_ADORNMENT.match(line)
        # overlined title: adornment, title, same adornment
        if over and index + 2 < len(lines) and lines[index + 1].strip() and RST_ADORNMENT.match(lines[index + 2]) \
                and lines[index + 2].strip()[0] == over.group(1):
            style, heading, index = (over.group(1), True), lines[index + 1].strip(), index + 3
        elif line.strip() and not over and index + 1 < len(lines) and (under := RST_ADORNMENT.match(lines[index + 1])) \
                and len(lines[index + 1].rstrip()) >= len(line.rstrip()) * 0.6 and not line.startswith(" "):
            style, heading, index = (under.group(1), False), line.strip(), index + 2
        else:
            result.append(line)
            index += 1
            continue
        if style not in styles:
            styles.append(style)
        level = min(6, styles.index(style) + 1)
        title = title or heading
        result.append(f"{'#' * level} {heading}")
    return result, title


def load_rst_document(path: Path) -> LoadedDocument:
    lines, title = rst_markdown(read_text_guess(path))
    return _document(lines, "rst", title)


ADOC_HEADING = re.compile(r"^(={1,6})\s+(\S.*)$")
ADOC_ATTRIBUTE = re.compile(r"^:(author|revdate|email):\s*(.*)$", re.IGNORECASE)


def load_asciidoc_document(path: Path) -> LoadedDocument:
    lines, title, attributes = [], "", {}
    for line in read_text_guess(path).splitlines():
        heading = ADOC_HEADING.match(line)
        attribute = ADOC_ATTRIBUTE.match(line)
        if heading:
            level = len(heading.group(1))
            title = title or (heading.group(2) if level == 1 else "")
            lines.append(f"{'#' * level} {heading.group(2).strip()}")
        elif attribute:
            attributes[attribute.group(1).lower()] = attribute.group(2)
        else:
            lines.append(line)
    return _document(lines, "asciidoc", title, attributes.get("author", ""), attributes.get("revdate", ""))


ORG_HEADING = re.compile(r"^(\*{1,6})\s+(?:(?:TODO|DONE)\s+)?(.+?)(?:\s+:[\w@:]+:)?\s*$")
ORG_KEYWORD = re.compile(r"^#\+(TITLE|AUTHOR|DATE):\s*(.*)$", re.IGNORECASE)


def load_org_document(path: Path) -> LoadedDocument:
    lines, keywords, block = [], {}, False
    for line in read_text_guess(path).splitlines():
        if re.match(r"^\s*#\+BEGIN_", line, re.IGNORECASE):
            block = True
        elif re.match(r"^\s*#\+END_", line, re.IGNORECASE):
            block = False
        keyword = None if block else ORG_KEYWORD.match(line)
        heading = None if block else ORG_HEADING.match(line)
        if keyword:
            keywords[keyword.group(1).upper()] = keyword.group(2)
        elif heading:
            lines.append(f"{'#' * len(heading.group(1))} {heading.group(2)}")
        else:
            lines.append(line)
    return _document(lines, "org", keywords.get("TITLE", ""), keywords.get("AUTHOR", ""), keywords.get("DATE", ""))


# ---------------------------------------------------------------------------
# LaTeX
# ---------------------------------------------------------------------------

LATEX_HEADINGS = {"part": 1, "chapter": 1, "section": 2, "subsection": 3, "subsubsection": 4, "paragraph": 5,
                  "subparagraph": 6}
LATEX_DROPPED = {"label", "includegraphics", "bibliographystyle", "bibliography", "usepackage", "documentclass",
                 "vspace", "hspace", "setlength", "addtolength", "pagestyle", "thispagestyle", "input", "include",
                 "newcommand", "renewcommand", "providecommand", "DeclareMathOperator", "hypersetup", "graphicspath",
                 "addbibresource", "setcounter", "newenvironment", "renewenvironment"}
LATEX_DROPPED_ENVIRONMENTS = ("tikzpicture", "pgfpicture", "comment", "filecontents")
LATEX_SYMBOLS = [(r"\\\\(\[[^\]]*\])?", "\n"), (r"\\(?:&|%|\$|#|_|\{|\})", None), (r"~", " "), (r"---", "—"),
                 (r"--", "–"), (r"``|''", '"'), (r"\\(?:ldots|dots)\b", "…"), (r"\\(?:quad|qquad|,|;|!| )", " ")]
LATEX_TABULAR = {"tabular", "tabularx", "array", "longtable", "tabulary"}
LATEX_COLUMN_SPEC = re.compile(r"^[lcrpmbXS|@{}<>0-9.\\a-z*\s-]*$")
LATEX_COMMAND = re.compile(r"\\([A-Za-z@]+)\*?")


def _braced(text: str, start: int) -> tuple[str, int] | None:
    """(content, index after the closing brace) of the group opening at text[start] == '{'."""
    if start >= len(text) or text[start] != "{":
        return None
    depth = 0
    for index in range(start, len(text)):
        char = text[index]
        if char == "\\":
            continue
        if char == "{" and (index == 0 or text[index - 1] != "\\"):
            depth += 1
        elif char == "}" and text[index - 1] != "\\":
            depth -= 1
            if depth == 0:
                return text[start + 1:index], index + 1
    return None


def _skip_options(text: str, index: int) -> int:
    while index < len(text) and text[index] in " \t":
        index += 1
    if index < len(text) and text[index] == "[":
        end = text.find("]", index)
        if end != -1:
            return end + 1
    return index


def _latex_metadata(text: str, name: str) -> str:
    match = re.search(r"\\" + name + r"\s*(?:\[[^\]]*\])?\s*\{", text)
    if not match:
        return ""
    found = _braced(text, match.end() - 1)
    return " ".join(latex_plain(found[0]).split()) if found else ""


def _latex_commands(text: str) -> str:
    """One pass over the commands: headings, lists, notes, citations, links; unknown ones keep their argument."""
    out: list[str] = []
    position = 0
    for match in LATEX_COMMAND.finditer(text):
        if match.start() < position:
            continue
        name = match.group(1)
        out.append(text[position:match.start()])
        position = match.end()
        after = _skip_options(text, position)
        argument = _braced(text, after)
        if name in ("begin", "end") and argument:
            position = argument[1]
            if name == "begin" and argument[0].rstrip("*") in LATEX_TABULAR:
                for _ in range(2):                          # the width and the column specification ({lcr|p{3cm}})
                    spec = _braced(text, _skip_options(text, position))
                    if spec is None or not LATEX_COLUMN_SPEC.match(spec[0]):
                        break
                    position = spec[1]
            out.append("\n")
            continue
        if name == "item":
            position = after
            out.append("\n- ")
            continue
        if name in ("maketitle", "tableofcontents", "newpage", "clearpage", "noindent", "centering", "hline", "toprule",
                    "midrule", "bottomrule", "par", "medskip", "bigskip", "smallskip", "appendix", "frontmatter",
                    "mainmatter", "backmatter", "listoffigures", "listoftables", "printbibliography"):
            out.append("\n" if name in ("par", "newpage", "clearpage") else "")
            continue
        if argument is None:
            continue                                        # \alpha, \today...: dropped
        content, end = argument
        position = end
        if name in LATEX_HEADINGS:
            out.append(f"\n{'#' * LATEX_HEADINGS[name]} {' '.join(latex_plain(content).split())}\n")
        elif name in LATEX_DROPPED or name in ("title", "author", "date", "thanks"):
            continue
        elif name == "footnote":
            out.append(f" (note: {content})")
        elif name in ("cite", "citep", "citet", "parencite", "textcite", "autocite"):
            out.append(f"[{content}]")
        elif name in ("ref", "eqref", "autoref", "cref", "Cref", "pageref"):
            out.append(f"[{content}]")
        elif name == "href":
            second = _braced(text, position)
            if second:
                out.append(f"{second[0]} ({content})")
                position = second[1]
            else:
                out.append(content)
        elif name == "caption":
            out.append(f"\nCaption: {content}\n")
        else:
            out.append(content)                             # \emph{x}, \textbf{x}, \url{x}, \textsc{x}...
    out.append(text[position:])
    return "".join(out)


def latex_plain(text: str) -> str:
    """Readable text of a LaTeX fragment (commands stripped, nested groups resolved)."""
    for _ in range(6):                                      # nested commands: a few passes
        stripped = _latex_commands(text)
        if stripped == text:
            break
        text = stripped
    for pattern, replacement in LATEX_SYMBOLS:
        text = re.sub(pattern, (lambda m: m.group(0)[-1]) if replacement is None else replacement, text)
    return text.replace("{", "").replace("}", "")


def latex_markdown(source: str) -> tuple[list[str], str, str, str]:
    """(lines with Markdown headings, title, author, date) of a LaTeX source."""
    text = "\n".join(re.sub(r"(?<!\\)%.*$", "", line) for line in source.splitlines())
    title, author, date = (_latex_metadata(text, name) for name in ("title", "author", "date"))
    body = re.search(r"\\begin\{document\}(.*?)(?:\\end\{document\}|$)", text, re.DOTALL)
    text = body.group(1) if body else text
    for environment in LATEX_DROPPED_ENVIRONMENTS:
        text = re.sub(r"\\begin\{" + environment + r"\*?\}.*?\\end\{" + environment + r"\*?\}", "", text, flags=re.DOTALL)
    plain = latex_plain(text)
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in plain.splitlines()]
    collapsed: list[str] = []
    for line in lines:
        if line or (collapsed and collapsed[-1]):
            collapsed.append(line)
    return collapsed, title, author, date


def load_latex_document(path: Path) -> LoadedDocument:
    lines, title, author, date = latex_markdown(read_text_guess(path))
    return _document(lines, "latex", title, author, date if _iso_date(date) else "")


# ---------------------------------------------------------------------------
# Subtitles
# ---------------------------------------------------------------------------

SUB_TIME = r"(\d{1,2}:)?(\d{1,2}):(\d{2})[,.](\d{1,3})"
SUB_CUE = re.compile(rf"^\s*{SUB_TIME}\s*-->\s*{SUB_TIME}")
SUB_TAGS = re.compile(r"<[^>]+>|\{\\[^}]*\}")


def _clock(hours: str | None, minutes: str, seconds: str) -> str:
    return f"{int((hours or '0').rstrip(':')):02d}:{int(minutes):02d}:{int(seconds):02d}"


def _cue_text(text: str) -> str:
    voice = re.match(r"^<v(?:\.[\w.]+)?\s+([^>]+)>", text)
    clean = SUB_TAGS.sub("", text).replace("\\N", " ").replace("\\n", " ").replace("\\h", " ")
    clean = " ".join(clean.split())
    return f"{voice.group(1).strip()}: {clean}" if voice and clean else clean


def _subtitle_sections(cues: list[tuple[str, str]]) -> list[Section]:
    sections = []
    for start in range(0, len(cues), SUBTITLE_CUES_PER_SECTION):
        block = cues[start:start + SUBTITLE_CUES_PER_SECTION]
        text = "\n".join(f"[{when}] {line}" for when, line in block)
        sections.append(Section(text, f"{block[0][0]}-{block[-1][0]}"))
    return sections


def srt_vtt_cues(text: str) -> list[tuple[str, str]]:
    """(start time, text) of every cue of an SRT or WebVTT file (NOTE / STYLE / REGION blocks skipped)."""
    cues = []
    for block in re.split(r"\n\s*\n", text.replace("\r\n", "\n").replace("\r", "\n")):
        lines = [line for line in block.split("\n") if line.strip()]
        timing = next((index for index, line in enumerate(lines) if SUB_CUE.match(line)), None)
        if timing is None:
            continue
        match = SUB_CUE.match(lines[timing])
        body = _cue_text(" ".join(lines[timing + 1:]))
        if body:
            cues.append((_clock(match.group(1), match.group(2), match.group(3)), body))
    return cues


def ass_cues(text: str) -> tuple[list[tuple[str, str]], str]:
    """(cues, title) of an ASS / SSA script: the Dialogue lines of [Events] in their Format."""
    fields: list[str] = []
    cues, title, section = [], "", ""
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            section = stripped.lower()
        elif section == "[script info]" and stripped.lower().startswith("title:"):
            title = stripped.split(":", 1)[1].strip()
        elif section == "[events]" and stripped.lower().startswith("format:"):
            fields = [name.strip().lower() for name in stripped.split(":", 1)[1].split(",")]
        elif section == "[events]" and stripped.lower().startswith("dialogue:") and fields:
            values = stripped.split(":", 1)[1].split(",", len(fields) - 1)
            row = dict(zip(fields, (value.strip() for value in values)))
            start = re.match(r"(\d+):(\d{2}):(\d{2})", row.get("start", ""))
            body = _cue_text(row.get("text", ""))
            if start and body:
                speaker = row.get("name", "")
                cues.append((_clock(start.group(1), start.group(2), start.group(3)), f"{speaker}: {body}" if speaker else body))
    return cues, title


def sbv_lrc_cues(text: str) -> list[tuple[str, str]]:
    """SBV (0:00:01.000,0:00:04.000 then the text) and LRC ([mm:ss.xx] lyrics) cues."""
    cues: list[tuple[str, str]] = []
    lines = text.splitlines()
    for index, line in enumerate(lines):
        sbv = re.match(r"^(\d+):(\d{2}):(\d{2})\.\d+,\d+:\d{2}:\d{2}\.\d+\s*$", line.strip())
        if sbv and index + 1 < len(lines) and lines[index + 1].strip():
            cues.append((_clock(sbv.group(1), sbv.group(2), sbv.group(3)), _cue_text(lines[index + 1])))
            continue
        for lrc in re.finditer(r"\[(\d{1,3}):(\d{2})(?:[.:]\d{1,3})?\]", line):
            words = _cue_text(re.sub(r"\[[^\]]*\]", "", line))
            if words:
                minutes = int(lrc.group(1))
                cues.append((_clock(str(minutes // 60), str(minutes % 60), lrc.group(2)), words))
    return cues


def load_subtitles_document(path: Path) -> LoadedDocument:
    text = read_text_guess(path)
    suffix = path.suffix.lower()
    title = ""
    if suffix in (".ass", ".ssa"):
        cues, title = ass_cues(text)
    elif suffix in (".sbv", ".lrc"):
        cues = sbv_lrc_cues(text)
        found = re.search(r"^\[ti:([^\]]*)\]", text, re.MULTILINE | re.IGNORECASE)
        title = found.group(1).strip() if found else ""
    else:
        cues = srt_vtt_cues(text)
    return LoadedDocument(_subtitle_sections(cues), title, extractor="subtitles")


# ---------------------------------------------------------------------------
# Man pages (roff / mdoc)
# ---------------------------------------------------------------------------

ROFF_GLYPHS = {"em": "—", "en": "–", "bu": "•", "aq": "'", "dq": '"', "lq": '"', "rq": '"', "oq": "'", "cq": "'",
               "co": "©", "rg": "®", "tm": "™", "mu": "×", "de": "°", "+-": "±", "<=": "≤", ">=": "≥", "->": "→",
               "<-": "←", "hy": "-", "ga": "`", "ti": "~", "ha": "^", "rs": "\\", "sl": "/", "fm": "′"}
ROFF_ESCAPE = re.compile(r"\\(?:f(?:\[[^\]]*\]|\(..|.)|\((..)|\[([^\]]*)\]|\*(?:\[[^\]]*\]|\(..|.)|s[-+]?\d+|[&c%:|^!{}]|"
                         r"(-)|(e)|( |~|0)|(.))")
ROFF_BREAKS = {"PP", "LP", "P", "sp", "br", "Pp", "Lp", "bp"}
ROFF_IGNORED = {"nf", "fi", "RS", "RE", "ad", "na", "hy", "nh", "ft", "ps", "in", "ti", "ne", "so", "ll", "ta", "UC",
                "Dd", "Os", "Bl", "El", "Bd", "Ed", "ns", "rs", "EE", "EX", "ds", "nr", "if", "ie", "el", "ig", "mso",
                "Ns", "Pf", "Op", "Oo", "Oc", "Ek", "Bk", "Ux", "Bx", "cs", "ss", "fam", "lf", "pl", "po", "vs"}
ROFF_ALTERNATING = {"BR", "RB", "BI", "IB", "IR", "RI"}


def _roff_inline(text: str) -> str:
    def escape(match: re.Match) -> str:
        two, named, dash, backslash, space, other = match.groups()
        if two or named:
            return ROFF_GLYPHS.get((two or named).strip(), "")
        if dash:
            return "-"
        if backslash:
            return "\\"
        if space:
            return " "
        return other or ""
    return ROFF_ESCAPE.sub(escape, text)


def _roff_arguments(text: str) -> list[str]:
    return [a[1:-1] if len(a) > 1 and a.startswith('"') and a.endswith('"') else a for a in re.findall(r'"[^"]*"|\S+', text)]


def man_markdown(source: str) -> tuple[list[str], str, str]:
    """(lines with Markdown headings, title "name(section)", date) of a roff man page or an mdoc page."""
    lines: list[str] = []
    title = date = ""
    skipping = False
    tag_next = False
    for raw in source.splitlines():
        if skipping:
            skipping = raw.strip() != ".."
            continue
        if raw.startswith((".\\\"", "'\\\"", '.\\"', "\\\"")) or raw.strip() in (".", "'"):
            continue
        if raw.startswith((".", "'")) and len(raw) > 1:
            parts = raw[1:].strip().split(None, 1)
            if not parts:
                continue
            macro, rest = parts[0], parts[1] if len(parts) > 1 else ""
            arguments = [_roff_inline(a) for a in _roff_arguments(rest)]
            if macro in ("de", "de1", "am"):
                skipping = True
            elif macro in ("TH", "Dt"):
                if arguments:
                    title = f"{arguments[0]}({arguments[1]})" if len(arguments) > 1 else arguments[0]
                    date = arguments[2] if macro == "TH" and len(arguments) > 2 else date
            elif macro in ("SH", "Sh"):
                lines += ["", f"## {' '.join(arguments).strip()}", ""]
            elif macro in ("SS", "Ss"):
                lines += ["", f"### {' '.join(arguments).strip()}", ""]
            elif macro in ROFF_BREAKS:
                lines.append("")
            elif macro == "TP":
                lines.append("")
                tag_next = True
            elif macro in ("IP", "It"):
                lines.append(f"- {' '.join(arguments)}".rstrip())
            elif macro in ROFF_ALTERNATING:
                lines.append("".join(arguments))
            elif macro == "Fl":
                lines.append(" ".join(f"-{a}" for a in arguments))
            elif macro == "Nd":
                lines.append(f"— {' '.join(arguments)}")
            elif macro in ROFF_IGNORED or not arguments:
                continue
            else:
                lines.append(" ".join(arguments))          # .B .I .SM .Nm .Ar .Xr...: the text of their arguments
            continue
        text = _roff_inline(raw)
        if tag_next:
            text, tag_next = f"- {text}", False
        lines.append(text)
    return lines, title, date


def load_man_document(path: Path) -> LoadedDocument:
    lines, title, date = man_markdown(read_text_guess(path))
    return _document(lines, "man", title, date=date)


# ---------------------------------------------------------------------------
# MHTML (a web page saved as one MIME file)
# ---------------------------------------------------------------------------

def load_mhtml_document(path: Path) -> LoadedDocument:
    message = email.message_from_bytes(path.read_bytes()[:MAX_TEXT_BYTES], policy=email.policy.default)
    markup = ""
    for part in message.walk():
        if part.get_content_type() == "text/html":
            try:
                markup = str(part.get_content())
            except Exception:                   # an unknown charset or a broken transfer encoding: the raw bytes
                markup = _decoded_payload(part)
            break
    text = html_text(markup)
    match = HTML_TITLE.search(markup[:20000])
    title = re.sub(r"\s+", " ", match.group(1)).strip() if match else str(message.get("Subject") or "")
    return LoadedDocument([Section(text, "page")] if text else [], title, extractor="mhtml")
