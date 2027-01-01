"""
The songbook PDF of one or more ChordPro songs.

latex_source(): a LuaLaTeX document compiled by the tool layer with CarlEgid's document machinery (the TeX sandbox
and environment of engine/tools/files/documents.py, the fonts it resolves): a title per song (artist, key, capo,
tempo), the chord diagrams of the song (a PNG drawn by chord_diagrams.py), the sections with their labels (the
chorus indented with a rule), every chord printed over the syllable it falls on (a box whose top line is the chord
and whose bottom line is the lyric, so long chords never overlap), comments in italics, tab sections in a
monospaced font; with several songs a table of contents and one song per page. Every text of the song is escaped:
nothing written in a chord sheet reaches TeX as a command.

pillow_pdf(): the same layout drawn page by page with Pillow, used when LuaLaTeX is missing or fails (a raster PDF,
plainer but always available).
"""

from __future__ import annotations

from pathlib import Path

from engine.formats.musician_files.chordpro import Line, Song, sounding_key

PAGES_IN_MEMORY = 40                       # Pillow pages kept before they are appended to the PDF (3.5 MB each)

TEX_SPECIALS = {"\\": r"\textbackslash{}", "{": r"\{", "}": r"\}", "$": r"\$", "&": r"\&", "#": r"\#", "_": r"\_",
                "%": r"\%", "^": r"\textasciicircum{}", "~": r"\textasciitilde{}"}


def tex_escape(text: str) -> str:
    return "".join(TEX_SPECIALS.get(char, char) for char in text)


def _facts(song: Song) -> str:
    facts = []
    if song.first("key"):
        facts.append(f"Key {song.first('key')}")
    if song.capo:
        facts.append(f"Capo {song.capo}" + (f" (sounds in {sounding_key(song)})" if song.key_guess() else ""))
    if song.first("tempo"):
        facts.append(f"{song.first('tempo')} bpm")
    if song.first("time"):
        facts.append(song.first("time"))
    return " · ".join(facts)


def _tex_line(line: Line) -> str:
    if not any(s.chord for s in line.segments):
        return tex_escape(line.lyric) or "~"
    out = []
    for segment in line.segments:
        text = segment.text
        if not segment.chord:
            out.append(tex_escape(text))
            continue
        if text.startswith(" "):
            word, rest = "", text
        else:                                   # the chord's box holds the first word; the rest can break lines
            word, space, tail = text.partition(" ")
            rest = space + tail
        out.append(r"\ch{" + tex_escape(segment.chord) + "}{" + (tex_escape(word) or "~") + "}" + tex_escape(rest))
    return "".join(out)


def latex_source(songs: list[Song], diagrams: list[Path | None], body_font: str = "", title: str = "") -> str:
    font = f"\\setmainfont{{{tex_escape(body_font)}}}\n" if body_font else ""
    out = [r"\documentclass[11pt]{article}", r"\usepackage{fontspec}", font.rstrip("\n"),
           r"\usepackage[a4paper,margin=1.8cm]{geometry}", r"\usepackage{graphicx}", r"\usepackage{xcolor}",
           r"\definecolor{chordcolor}{RGB}{170,30,30}", r"\setlength{\parindent}{0pt}", r"\setlength{\parskip}{0pt}",
           r"\pagestyle{plain}",
           r"\newcommand{\ch}[2]{\leavevmode\vbox{\hbox{\strut{\small\bfseries\color{chordcolor}#1}\hspace{0.35em}}"
           r"\hbox{\strut #2}}}",
           r"\newcommand{\songline}[1]{\noindent #1\par}",
           r"\begin{document}"]
    out = [line for line in out if line]
    if len(songs) > 1:
        out += [r"\begin{center}{\Huge\bfseries " + tex_escape(title or "Songbook") + r"}\end{center}", r"\vspace{1em}",
                r"\tableofcontents", r"\clearpage"]
    for number, (song, diagram) in enumerate(zip(songs, diagrams)):
        if number:
            out.append(r"\clearpage")
        name = tex_escape(song.title or f"Song {number + 1}")
        out.append(r"\section*{" + name + "}")
        if len(songs) > 1:
            out.append(r"\addcontentsline{toc}{section}{" + name + "}")
        subtitle = " — ".join(tex_escape(v) for v in (song.first("subtitle"), ", ".join(song.meta.get("artist", []))) if v)
        if subtitle:
            out.append(r"{\large " + subtitle + r"}\par")
        facts = _facts(song)
        if facts:
            out.append(r"{\small\itshape " + tex_escape(facts) + r"}\par")
        if diagram is not None:
            out.append(r"\vspace{0.6em}\includegraphics[width=\linewidth,height=0.22\textheight,keepaspectratio]{"
                       + diagram.name + r"}\par")
        out.append(r"\vspace{0.8em}")
        for section in song.sections:
            chorus = section.kind == "chorus"
            if section.kind or section.label:
                out.append(r"\vspace{0.5em}{\bfseries " + tex_escape(section.label or section.kind.capitalize()) + r"}\par")
            if chorus:
                out.append(r"\begin{list}{}{\leftmargin=1.2em}\item[]")
            for line in section.lines:
                if line.kind == "lyrics":
                    out.append(r"\songline{" + _tex_line(line) + "}")
                elif line.kind == "comment":
                    out.append(r"{\itshape\color{gray} " + tex_escape(line.text) + r"}\par")
                elif line.kind == "chorus":
                    out.append(r"{\bfseries " + tex_escape(line.text or "Chorus") + r"}\par")
                elif line.kind == "raw":
                    out.append(r"{\ttfamily " + tex_escape(line.text).replace(" ", "~") + r"}\par")
                else:
                    out.append(r"\vspace{0.6em}")
            if chorus:
                out.append(r"\end{list}")
    out.append(r"\end{document}")
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------------------
# Pillow fallback
# ---------------------------------------------------------------------------

def pillow_pdf(songs: list[Song], diagrams: list[Path | None], target: Path, dpi: int = 110) -> Path:
    from PIL import Image, ImageDraw, ImageFont

    def font(size):
        try:
            return ImageFont.load_default(size=size)
        except TypeError:
            return ImageFont.load_default()

    width, height = int(8.27 * dpi), int(11.69 * dpi)
    margin = int(0.7 * dpi)
    title_font, text_font, chord_font, small = font(int(dpi * 0.26)), font(int(dpi * 0.15)), font(int(dpi * 0.13)), font(int(dpi * 0.12))
    line_h = int(dpi * 0.2)
    pages: list = []
    state: dict = {"written": False}
    target = Path(target)

    def flush():
        """The finished pages appended to the PDF: a songbook of hundreds of songs never holds every page."""
        if pages:
            pages[0].save(target, "PDF", resolution=dpi, save_all=True, append_images=pages[1:],
                          append=state["written"])
            state["written"] = True
            pages.clear()

    def new_page():
        if len(pages) >= PAGES_IN_MEMORY:
            flush()
        page = Image.new("RGB", (width, height), "white")
        pages.append(page)
        state["draw"] = ImageDraw.Draw(page)
        state["page"] = page
        state["y"] = margin

    def room(needed: int):
        if state["y"] + needed > height - margin:
            new_page()

    for song, diagram in zip(songs, diagrams):
        new_page()
        draw = state["draw"]
        draw.text((margin, state["y"]), song.title or "Song", fill="black", font=title_font)
        state["y"] += int(dpi * 0.4)
        for text in (", ".join(song.meta.get("artist", [])), _facts(song)):
            if text:
                state["draw"].text((margin, state["y"]), text, fill=(90, 90, 90), font=small)
                state["y"] += line_h
        if diagram is not None and diagram.exists():
            with Image.open(diagram) as picture:
                image = picture.convert("RGB")
            ratio = min(1.0, (width - 2 * margin) / image.width, (height * 0.22) / image.height)
            image = image.resize((max(1, int(image.width * ratio)), max(1, int(image.height * ratio))))
            room(image.height + line_h)
            state["page"].paste(image, (margin, state["y"]))
            state["y"] += image.height + line_h // 2
        for section in song.sections:
            indent = margin + (int(dpi * 0.25) if section.kind == "chorus" else 0)
            if section.kind or section.label:
                room(line_h * 2)
                state["y"] += line_h // 2
                state["draw"].text((margin, state["y"]), section.label or section.kind.capitalize(), fill="black", font=chord_font)
                state["y"] += line_h
            for line in section.lines:
                draw = state["draw"]
                if line.kind == "lyrics":
                    has_chords = any(s.chord for s in line.segments)
                    room(line_h * (2 if has_chords else 1))
                    x, chord_end = indent, indent
                    base = state["y"] + (line_h if has_chords else 0)
                    for segment in line.segments:
                        if segment.chord:
                            x = max(x, chord_end)
                            state["draw"].text((x, state["y"]), segment.chord, fill=(170, 30, 30), font=chord_font)
                            chord_end = x + draw.textlength(segment.chord + " ", font=chord_font)
                        state["draw"].text((x, base), segment.text, fill="black", font=text_font)
                        x += draw.textlength(segment.text, font=text_font)
                    state["y"] = base + line_h
                elif line.kind in ("comment", "chorus"):
                    room(line_h)
                    state["draw"].text((indent, state["y"]), line.text or "Chorus", fill=(110, 110, 110), font=small)
                    state["y"] += line_h
                elif line.kind == "raw":
                    room(line_h)
                    state["draw"].text((indent, state["y"]), line.text, fill="black", font=small)
                    state["y"] += line_h
                else:
                    state["y"] += line_h // 2
    if not pages and not state["written"]:
        new_page()
    flush()
    return target
