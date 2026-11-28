"""
LaTeX papers: the sources, the log of a compilation and the PDF, checked by code.

  read_project(main)    the main .tex and the files it \\input / \\include (only inside the paper's folder), with
                        comments removed and every line numbered: citations, labels, references, figures, the
                        bibliography files, the document class, the abstract, the author block, TODO markers
  source_report()       \\cite keys missing from the .bib files, unused entries, \\ref without \\label, figures not
                        found, absolute figure paths, TODO / FIXME left in the text
  parse_log(text)       overfull / underfull boxes (amount and lines), undefined references and citations with
                        their input line, multiply defined labels, missing files, errors with their l.<line>, the
                        "rerun" requests; the log's 79-column wrapping undone first
  pdf_facts(pdf)        pages, page sizes, fonts (embedded? Type 3?) and the resolution of every image: poppler's
                        pdffonts / pdfimages when installed, pypdf otherwise (no image resolution then)
  venue checks          engine/domains/science/academic/venues.py turns the rules of a venue into findings on these facts
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

CITE = re.compile(r"\\(?:no)?(?:cite|citep|citet|citealp|citeauthor|citeyear|parencite|textcite|autocite|footcite|"
                  r"fullcite|smartcite|supercite|Cite|Citep|Citet|Parencite|Textcite|Autocite)\*?"
                  r"(?:\s*\[[^\]]*\]){0,2}\s*\{([^}]*)\}")
LABEL = re.compile(r"\\label\s*\{([^}]*)\}")
REF = re.compile(r"\\(?:ref|eqref|autoref|cref|Cref|pageref|vref|nameref|subref)\*?\s*\{([^}]*)\}")
INCLUDE = re.compile(r"\\(?:input|include|subfile)\s*\{([^}]*)\}")
GRAPHICS = re.compile(r"\\includegraphics\*?\s*(?:\[[^\]]*\])?\s*\{([^}]*)\}")
BIBLIOGRAPHY = re.compile(r"\\(?:bibliography|addbibresource)\s*(?:\[[^\]]*\])?\s*\{([^}]*)\}")
DOCUMENTCLASS = re.compile(r"\\documentclass\s*(?:\[([^\]]*)\])?\s*\{([^}]*)\}")
TODO = re.compile(r"\\todo\b|\bTODO\b|\bFIXME\b|\bXXX\b|\?\?\?")
GRAPHIC_EXTENSIONS = ("", ".pdf", ".png", ".jpg", ".jpeg", ".eps", ".svg")
MAX_FILES = 200


def strip_comment(line: str) -> str:
    """The line without its % comment (an escaped \\% is kept)."""
    match = re.search(r"(?<!\\)%", line)
    return line[:match.start()] if match else line


@dataclass
class Project:
    main: Path
    lines: list[tuple[Path, int, str]] = field(default_factory=list)      # (file, line number, text without comment)
    missing_inputs: list[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "\n".join(line for _, _, line in self.lines)

    def where(self, file: Path, line: int) -> str:
        try:
            name = file.relative_to(self.main.parent)
        except ValueError:
            name = file.name
        return f"{name}:{line}"


def read_project(main: Path) -> Project:
    project = Project(main)
    root = main.parent.resolve()
    seen: set[Path] = set()

    def visit(path: Path) -> None:
        if path in seen or len(seen) >= MAX_FILES:
            return
        seen.add(path)
        for number, raw in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            text = strip_comment(raw)
            project.lines.append((path, number, text))
            for name in INCLUDE.findall(text):
                # TeX resolves a nested \input against the main file's folder; the containing file's folder is
                # kept as a fallback (review 2026-10-29)
                for folder in (root, path.parent):
                    target = (folder / name.strip()).resolve()
                    if target.suffix != ".tex":
                        target = target.with_name(target.name + ".tex")
                    if target.is_file():
                        break
                if not target.is_relative_to(root):
                    project.missing_inputs.append(f"{name} (outside the paper's folder: not read)")
                elif target.is_file():
                    visit(target)
                else:
                    project.missing_inputs.append(name)

    visit(main.resolve())
    return project


def _keys(pattern: re.Pattern, project: Project) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for file, number, text in project.lines:
        for group in pattern.findall(text):
            for key in (k.strip() for k in group.split(",")):
                if key:
                    found.setdefault(key, []).append(project.where(file, number))
    return found


def document_class(project: Project) -> tuple[str, list[str]]:
    match = DOCUMENTCLASS.search(project.text)
    if not match:
        return "", []
    return match.group(2).strip(), [o.strip() for o in (match.group(1) or "").split(",") if o.strip()]


def environment(project: Project, name: str) -> str:
    match = re.search(r"\\begin\{" + re.escape(name) + r"\}(.*?)\\end\{" + re.escape(name) + r"\}", project.text,
                      re.DOTALL)
    return match.group(1) if match else ""


def plain_words(latex: str) -> list[str]:
    """Words of LaTeX text: commands with their arguments of citations / labels removed, math dropped."""
    text = re.sub(r"\$[^$]*\$|\\\(.*?\\\)|\\\[.*?\\\]", " ", latex, flags=re.DOTALL)
    text = CITE.sub(" ", REF.sub(" ", LABEL.sub(" ", text)))
    text = re.sub(r"\\(?:begin|end|usepackage|documentclass|includegraphics|bibliography\w*|addbibresource)"
                  r"\s*(?:\[[^\]]*\])?\s*\{[^}]*\}", " ", text)
    text = re.sub(r"\\[a-zA-Z@]+\*?", " ", text)
    text = re.sub(r"[{}\\&~^_#]", " ", text)
    return re.findall(r"[^\W\d_][\w'-]*", text)


def abstract_text(project: Project) -> str:
    text = environment(project, "abstract")
    if not text:
        match = re.search(r"\\abstract\s*\{(.*?)\}\s*$", project.text, re.DOTALL | re.MULTILINE)
        text = match.group(1) if match else ""
    return re.sub(r"\\keywords\s*\{.*", "", text, flags=re.DOTALL)


def bib_files(project: Project) -> list[Path]:
    files = []
    for group in BIBLIOGRAPHY.findall(project.text):
        for name in (n.strip() for n in group.split(",")):
            if name:
                path = project.main.parent / (name if name.endswith(".bib") else name + ".bib")
                files.append(path)
    return files


def find_graphic(base: Path, name: str, graphicspath: list[str]) -> Path | None:
    for folder in [base, *[base / g for g in graphicspath]]:
        for extension in GRAPHIC_EXTENSIONS:
            candidate = folder / (name + extension)
            if candidate.is_file():
                return candidate
    return None


def source_report(project: Project, bib_keys: set[str] | None) -> dict:
    """Findings on the sources: {"citations", "missing_keys", "unused_entries", "undefined_refs", "unused_labels",
    "duplicate_labels", "figures_missing", "absolute_figures", "spaces_in_names", "todo", "missing_inputs"}."""
    citations = _keys(CITE, project)
    labels = _keys(LABEL, project)
    refs = _keys(REF, project)
    graphicspath = re.findall(r"\{([^{}]+)\}", " ".join(re.findall(r"\\graphicspath\s*\{((?:\{[^}]*\})+)\}",
                                                                     project.text)))
    figures_missing, absolute, spaces = [], [], []
    for file, number, text in project.lines:
        for name in GRAPHICS.findall(text):
            name = name.strip()
            where = project.where(file, number)
            if name.startswith(("/", "~")) or re.match(r"^[A-Za-z]:[\\/]", name):
                absolute.append(f"{name} ({where})")
            if " " in name:
                spaces.append(f"{name} ({where})")
            # against the main file's folder, as TeX does, then the containing file's (review 2026-10-29)
            if all(find_graphic(base, name, graphicspath) is None for base in (project.main.parent, file.parent)):
                figures_missing.append(f"{name} ({where})")
    todo = [f"{project.where(f, n)}: {t.strip()[:100]}" for f, n, t in project.lines if TODO.search(t)]
    keys = set(citations) - {"*"}
    report = {
        "citations": len(keys),
        "missing_keys": {k: v for k, v in citations.items() if bib_keys is not None and k != "*" and k not in bib_keys},
        "unused_entries": sorted(bib_keys - keys) if bib_keys is not None and "*" not in citations else [],
        "undefined_refs": {k: v for k, v in refs.items() if k not in labels},
        "unused_labels": sorted(k for k in labels if k not in refs),
        "duplicate_labels": {k: v for k, v in labels.items() if len(v) > 1},
        "figures_missing": figures_missing, "absolute_figures": absolute, "spaces_in_names": spaces, "todo": todo,
        "missing_inputs": project.missing_inputs,
    }
    return report


# --------------------------------------------------------------------------- #
# The log
# --------------------------------------------------------------------------- #

LOG_WIDTH = 79


def unwrap_log(text: str) -> list[str]:
    """TeX wraps the log at 79 columns: the pieces of a long line joined again."""
    lines, current = [], ""
    for raw in text.splitlines():
        current += raw
        if len(raw) != LOG_WIDTH:
            lines.append(current)
            current = ""
    if current:
        lines.append(current)
    return lines


BOX = re.compile(r"^(Overfull|Underfull) \\([hv])box \((?:([\d.]+)pt too (?:wide|high)|badness (\d+))\) "
                 r"(?:in paragraph|in alignment|detected|has occurred while \\output is active)"
                 r"(?: at lines? (\d+)(?:--(\d+))?)?")
UNDEFINED = re.compile(r"(?:LaTeX|Package natbib|Package biblatex) Warning: (Reference|Citation) [`'\"]([^'`\"]+)['\"] "
                       r"(?:on page \S+ )?undefined(?: on input line (\d+))?")
MULTIPLE = re.compile(r"LaTeX Warning: Label [`']([^']+)' multiply defined")
NOT_FOUND = re.compile(r"(?:LaTeX|Package \S+) Error: File [`']([^']+)' not found")
OPEN_FILE = re.compile(r"\(([^()\s]+\.(?:tex|sty|cls|bbl))")


def parse_log(text: str, overfull_min_pt: float = 1.0) -> dict:
    lines = unwrap_log(text)
    current = ""
    report: dict = {"overfull": [], "underfull": 0, "undefined": [], "multiply_defined": [], "missing_files": [],
                    "errors": [], "rerun": False, "font_warnings": 0}
    for index, line in enumerate(lines):
        for name in OPEN_FILE.findall(line):
            if name.endswith(".tex"):
                current = name.removeprefix("./")
        box = BOX.match(line)
        if box:
            kind, _, amount, _, start, end = box.groups()
            if kind == "Underfull":
                report["underfull"] += 1
            elif amount and float(amount) >= overfull_min_pt:
                where = f"{current or '?'}:{start}" + (f"-{end}" if end and end != start else "") if start else (
                    current or "?")
                report["overfull"].append({"pt": float(amount), "where": where, "box": box.group(2) + "box"})
            continue
        undefined = UNDEFINED.search(line)
        if undefined:
            report["undefined"].append({"kind": undefined.group(1).lower(), "key": undefined.group(2),
                                        "line": int(undefined.group(3)) if undefined.group(3) else None,
                                        "file": current or "?"})
            continue
        multiple = MULTIPLE.search(line)
        if multiple:
            report["multiply_defined"].append(multiple.group(1))
            continue
        missing = NOT_FOUND.search(line)
        if missing:
            report["missing_files"].append(missing.group(1))
        if line.startswith("! "):
            location = next((re.match(r"l\.(\d+)", n).group(1) for n in lines[index + 1:index + 12]
                             if re.match(r"l\.\d+", n)), None)
            report["errors"].append({"message": line[2:].strip()[:200], "file": current or "?",
                                     "line": int(location) if location else None})
        if "Rerun to get" in line or "Label(s) may have changed" in line or "Please rerun" in line:
            report["rerun"] = True
        if line.startswith("LaTeX Font Warning"):
            report["font_warnings"] += 1
    report["overfull"].sort(key=lambda box: -box["pt"])
    return report


# --------------------------------------------------------------------------- #
# The PDF
# --------------------------------------------------------------------------- #

def _columns(header: str, dashes: str) -> list[tuple[int, int]]:
    return [(m.start(), m.end()) for m in re.finditer(r"-+", dashes)]


def parse_pdffonts(output: str) -> list[dict]:
    lines = output.splitlines()
    dash_index = next((i for i, line in enumerate(lines) if line.startswith("---")), None)
    if dash_index is None:
        return []
    spans = _columns(lines[dash_index - 1] if dash_index else "", lines[dash_index])
    fonts = []
    for line in lines[dash_index + 1:]:
        if not line.strip():
            continue
        cells = [line[a:b + 1].strip() if i < len(spans) - 1 else line[a:].strip() for i, (a, b) in enumerate(spans)]
        if len(cells) < 4:
            continue
        fonts.append({"name": cells[0], "type": cells[1], "embedded": cells[3] == "yes"})
    return fonts


def parse_pdfimages(output: str) -> list[dict]:
    images = []
    for line in output.splitlines()[2:]:
        parts = line.split()
        if len(parts) < 14 or not parts[0].isdigit():
            continue
        if parts[2] not in ("image", "stencil"):
            continue                                  # soft masks share their image's resolution
        try:
            images.append({"page": int(parts[0]), "width": int(parts[3]), "height": int(parts[4]),
                           "x_ppi": int(parts[12]), "y_ppi": int(parts[13])})
        except ValueError:
            continue
    return images


def _run(argv: list[str]) -> str:
    from engine.core.platform import processes

    try:
        done = processes.run(argv, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout if done.returncode == 0 else ""


def pdf_facts(pdf: Path, pdffonts: str = "", pdfimages: str = "") -> dict:
    """
    {"pages", "sizes" (pt, distinct), "fonts", "images", "author_metadata", "page_texts", "tools"}; pdffonts /
    pdfimages are the paths of poppler's programs ("" = not installed: pypdf for the fonts, no image resolution).
    """
    from pypdf import PdfReader

    reader = PdfReader(str(pdf))
    sizes = sorted({(round(float(p.mediabox.width)), round(float(p.mediabox.height))) for p in reader.pages})
    texts = []
    for page in reader.pages:
        try:
            texts.append(page.extract_text() or "")
        except Exception:                             # a damaged page: its text is unknown, the rest goes on
            texts.append("")
    facts = {"pages": len(reader.pages), "sizes": sizes, "fonts": [], "images": [], "page_texts": texts,
             "author_metadata": str((reader.metadata or {}).get("/Author") or ""), "tools": []}
    if pdffonts:
        facts["fonts"] = parse_pdffonts(_run([pdffonts, str(pdf)]))
        facts["tools"].append("pdffonts (poppler)")
    else:
        facts["fonts"] = _pypdf_fonts(reader)
        facts["tools"].append("pypdf (fonts)")
    if pdfimages:
        facts["images"] = parse_pdfimages(_run([pdfimages, "-list", str(pdf)]))
        facts["tools"].append("pdfimages (poppler)")
    else:
        facts["images"] = None                        # resolution unknown without poppler
    return facts


def _pypdf_fonts(reader) -> list[dict]:
    fonts: dict[str, dict] = {}
    for page in reader.pages:
        resources = page.get("/Resources") or {}
        try:
            font_dict = resources.get("/Font") or {}
            items = font_dict.get_object().items()
        except AttributeError:
            continue
        for _, ref in items:
            font = ref.get_object()
            name = str(font.get("/BaseFont") or "?").lstrip("/")
            subtype = str(font.get("/Subtype") or "").lstrip("/")
            descriptor = font.get("/FontDescriptor")
            if descriptor is None and font.get("/DescendantFonts"):
                descendant = font["/DescendantFonts"][0].get_object()
                descriptor = descendant.get("/FontDescriptor")
            descriptor = descriptor.get_object() if descriptor is not None else {}
            embedded = subtype == "Type3" or any(k in descriptor for k in ("/FontFile", "/FontFile2", "/FontFile3"))
            fonts[name] = {"name": name, "type": "Type 3" if subtype == "Type3" else subtype, "embedded": embedded}
    return list(fonts.values())


PAPER_SIZES = {"a4": (595, 842), "letter": (612, 792)}


def paper_name(size: tuple[int, int]) -> str:
    for name, (width, height) in PAPER_SIZES.items():
        if abs(size[0] - width) <= 2 and abs(size[1] - height) <= 2:
            return name
    return f"{size[0]}x{size[1]} pt"


def references_page(page_texts: list[str]) -> int | None:
    """The 1-based page where the reference list starts (its heading), None when not found."""
    heading = re.compile(r"^\s*(?:\d+\.?\s*)?(References|Bibliography|Riferimenti bibliografici|Bibliografia|"
                         r"REFERENCES|BIBLIOGRAPHY)\s*$", re.MULTILINE)
    for number, text in enumerate(page_texts, 1):
        if heading.search(text or ""):
            return number
    return None
