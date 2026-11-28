"""
Writing: metre of poems (writing_metre, engine/domains/arts/writing/metre.py on the Music agent's lyrics engine) and print-ready
paperbacks (writing_print, engine/domains/arts/writing/printready.py):

  - a Dante sonnet recognised as a sonetto with crossed quatrains, its two lines off the endecasillabo listed;
    an ottava; an English sonnet shape;
  - trim sizes, KDP gutters by page count, spine and cover sizes computed by hand;
  - a PDF built here with pypdf: right / wrong page sizes, odd page count, too few pages, a standard font not
    embedded; the Pandoc command of the interior (geometry with bleed); build without Pandoc gives the install hint.
"""

from __future__ import annotations

import asyncio

import pytest

from engine.domains.arts.writing import printready
from engine.domains.arts.writing.metre import scan
from tests.unit.domains.humanities.geography.test_geography_agent import context_for

SONNET = """Tanto gentile e tanto onesta pare
la donna mia quand'ella altrui saluta,
ch'ogne lingua deven tremando muta,
e li occhi no l'ardiscon di guardare.

Ella si va, sentendosi laudare,
benignamente d'umiltà vestuta;
e par che sia una cosa venuta
da cielo in terra a miracol mostrare.

Mostrasi sì piacente a chi la mira,
che dà per li occhi una dolcezza al core,
che 'ntender no la può chi no la prova:

e par che de la sua labbia si mova
un spirito soave pien d'amore,
che va dicendo a l'anima: Sospira."""


def test_italian_sonnet():
    result = scan(SONNET)
    assert result["language"] == "it" and result["lines"] == 14 and result["stanza_shape"] == [4, 4, 3, 3]
    assert result["schemes"][:2] == ["ABBA", "ABBA"]
    assert result["forms"] == ["sonetto (4 + 4 + 3 + 3 endecasillabi, quartine a rime incrociate)"]
    assert result["metres"]["endecasillabo"] >= 12
    assert all(line["metre"] != "endecasillabo" for line in result["lines_off_the_main_metre"])


def test_ottava_and_free_verse():
    ottava = "\n".join(["canta la terra", "vola il mare", "suona la guerra", "chiama il pare",
                        "torna la serra", "salta il fare", "dorme il vento", "corre lento"])
    assert any("ottava rima" in form for form in scan(ottava, "it")["forms"])
    free = scan("the cat sat\non a mat\n\nand then it left the room quietly", "en")
    assert free["forms"][0].startswith("no closed form")


def test_trim_gutter_spine_cover():
    assert printready.trim_size("6x9") == (6.0, 9.0)
    assert printready.trim_size("148x210mm") == pytest.approx((148 / 25.4, 210 / 25.4))
    with pytest.raises(printready.PrintError):
        printready.trim_size("huge")
    assert [printready.gutter(n) for n in (24, 150, 151, 300, 301, 500, 700, 828)] == \
        [0.375, 0.375, 0.5, 0.5, 0.625, 0.625, 0.75, 0.875]
    with pytest.raises(printready.PrintError):
        printready.gutter(900)
    cover = printready.cover("6x9", 300, "cream")
    assert cover["spine_in"] == pytest.approx(0.75)                       # 300 x 0.0025
    assert cover["cover_in"] == pytest.approx([0.125 + 6 + 0.75 + 6 + 0.125, 9.25])
    assert printready.page_size((6.0, 9.0), True) == (6.125, 9.25)


def _pdf(path, pages, width_in, height_in, font=False):
    from pypdf import PdfWriter
    from pypdf.generic import DictionaryObject, NameObject

    writer = PdfWriter()
    for _ in range(pages):
        page = writer.add_blank_page(width=width_in * 72, height=height_in * 72)
        if font:
            helvetica = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                                          NameObject("/Subtype"): NameObject("/Type1"),
                                          NameObject("/BaseFont"): NameObject("/Helvetica")})
            page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject(
                {NameObject("/F1"): writer._add_object(helvetica)})})
    with open(path, "wb") as handle:
        writer.write(handle)
    return path


def test_check_pdf(tmp_path):
    good = printready.check_pdf(_pdf(tmp_path / "good.pdf", 200, 6.125, 9.25), "6x9", bleed=True)
    assert good["ready"] and good["pages"] == 200 and good["required_margins_in"]["inside_in"] == 0.5
    assert good["cover"]["spine_in"] == pytest.approx(200 * 0.002252, abs=1e-4)
    bad = printready.check_pdf(_pdf(tmp_path / "bad.pdf", 23, 6, 9, font=True), "6x9", bleed=True)
    assert not bad["ready"]
    joined = " | ".join(bad["issues"])
    assert "23 page(s) are not 6.125 x 9.250 in" in joined and "at least 24" in joined
    assert "fonts not embedded: Helvetica" in joined and "odd page count" in joined


def test_build_command_geometry(tmp_path):
    command = printready.build_command("pandoc", tmp_path / "book.md", tmp_path / "book.tex", "6x9", 320, True)
    geometry = next(c for c in command if c.startswith("geometry:"))
    assert "paperwidth=6.1250in,paperheight=9.2500in" in geometry and "inner=0.625in" in geometry
    assert "outer=0.500in" in geometry and "twoside" in geometry          # 0.375 + 0.125 bleed
    assert command[:5] == ["pandoc", str(tmp_path / "book.md"), "-t", "latex", "--standalone"]


def test_tools(services, tmp_path, monkeypatch):
    from engine.domains.arts.writing.tools import WritingMetreTool, WritingPrintTool
    from engine.domains.arts.writing import convert

    context = context_for(services)
    metre = asyncio.run(WritingMetreTool().run({"text": SONNET}, context))
    assert metre.ok and "sonetto" in metre.output
    poem = tmp_path / "poem.txt"
    poem.write_text(SONNET, encoding="utf-8")
    assert "sonetto" in asyncio.run(WritingMetreTool().run({"path": str(poem)}, context)).output
    pdf = _pdf(tmp_path / "interior.pdf", 30, 6, 9)
    checked = asyncio.run(WritingPrintTool().run({"action": "check", "path": str(pdf), "trim": "6x9"}, context))
    assert checked.ok and '"ready": true' in checked.output
    cover = asyncio.run(WritingPrintTool().run({"action": "cover", "trim": "a5", "pages": 100}, context))
    assert cover.ok and '"spine_in": 0.2252' in cover.output
    monkeypatch.setattr(convert, "find_pandoc", lambda settings=None: None)
    source = tmp_path / "book.md"
    source.write_text("# One\n\ntext\n")
    built = asyncio.run(WritingPrintTool().run({"action": "build", "path": str(source), "trim": "6x9"}, context))
    assert not built.ok and "andoc" in built.output
    assert not (context.workspace / "outputs").exists() or not list((context.workspace / "outputs").glob("*.tex"))


def test_declaration():
    from engine.domains.framework import registry

    agent = registry.get("writing")
    assert registry.validate(agent) == [] and "writing_metre" in agent.auto_tools
    assert "writing_print" not in agent.auto_tools                     # it writes into the outputs folder
