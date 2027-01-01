"""
The computed parts of the "writing" agent (engine/domains/arts/writing), on small fixtures with values worked out by hand:

  - readability: GULPEASE (elisions split), Flesch reading ease / Flesch-Kincaid, LIX, the syllable rule, bands;
  - manuscripts: Scrivener 3 / 2 binders (draft only), Manuskript zip and folder projects, novelWriter 2 and 1.x
    projects, plain text split in chapters;
  - stats and writing goals; the continuity report (name variants, ages, looks, invalid dates, weekdays, timeline);
  - proofing: own style rules, LanguageTool JSON, Hunspell output (programs mocked), dictionary lookup;
  - publishing: EPUB 3 build + structure check (+ read back by the knowledge loader), epubcheck JSON, NITF,
    NewsML-G2, ONIX 3.0, ISBN check digits; headlines; interview transcripts; conversion choice (+ a real Pandoc
    run when Pandoc is installed); WordPress request building with a fake client.
"""

from __future__ import annotations

import asyncio
import json
import zipfile
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree as ET

import pytest

NOVEL = """# Chapter 1

On Monday, 3 March 2025 Katherine Moore arrived in Bologna. Katherine was 34 years old. She looked at the rain.
"Too late," said Katherine. Her friend Tom waited in Bologna with a coffee. Tom had blue eyes.

# Chapter 2

On Tuesday, 10 March 2025 Katherine walked to the station with Tom. Katharine smiled. Tom's green eyes were tired.
Then they drove to Milan, and in Milan the night was cold.

# Chapter 3

On 1 March 2025 Katherine remembered the old house in Bologna. Katherine, aged 36, wrote a letter on 31 April 2025.
"""


# --------------------------------------------------------------------------- #
# Readability
# --------------------------------------------------------------------------- #

def test_gulpease_exact():
    from engine.domains.arts.writing.readability import analyse, gulpease, gulpease_band

    # 6 words, 24 letters, 2 sentences: 89 + (300*2 - 10*24) / 6 = 149
    assert gulpease("Il gatto dorme. Il cane abbaia.") == (149.0, 2, 6, 24)
    # elision split: L + amico + è + qui = 4 words, 10 letters, 1 sentence: 89 + (300 - 100) / 4 = 139
    assert gulpease("L'amico è qui.")[0] == 139.0
    long_words = "Considerazioni particolarmente approfondite sull'interpretazione costituzionale contemporanea."
    value, sentences, words, letters = gulpease(long_words)
    assert (sentences, words) == (1, 7) and value == pytest.approx(89 + (300 - 10 * letters) / 7)
    assert gulpease_band(85) .startswith("easy even") and gulpease_band(30).startswith("hard even")
    result = analyse("Il gatto dorme sul divano. " * 30, "it")
    assert result.indexes["gulpease"] == round(89 + (300 * 30 - 10 * 21 * 30) / (5 * 30), 1)
    assert "lix" in result.indexes and result.language == "it"


def test_flesch_and_syllables():
    from engine.domains.arts.writing import readability

    for word, expected in (("make", 1), ("table", 2), ("jumped", 1), ("wanted", 2), ("boxes", 2), ("pieces", 2),
                           ("beautiful", 3), ("readability", 5), ("the", 1), ("free", 1), ("makes", 1)):
        assert readability.heuristic_syllables(word) == expected, word
    readability._pyphen = False                                       # the documented rule, whatever is installed
    try:
        ease, grade, sentences, words, syllables, counter = readability.flesch("The cat sat on the mat.")
        assert (sentences, words, syllables, counter) == (1, 6, 6, "vowel-group rule")
        assert ease == pytest.approx(206.835 - 1.015 * 6 - 84.6 * 1)
        assert grade == pytest.approx(0.39 * 6 + 11.8 * 1 - 15.59)
        result = readability.analyse("The cat sat on the mat. " * 25, "en")
        assert result.indexes["flesch_reading_ease"] == round(206.835 - 1.015 * 6 - 84.6, 1)
        assert result.bands["flesch_reading_ease"] == "very easy"
    finally:
        readability._pyphen = None
    assert readability.lix("The cat sat on the mat.") == 6.0
    assert readability.lix("Extraordinary circumstances.") == pytest.approx(2 + 100)
    other = readability.analyse("Der Hund schläft. " * 10, "de")
    assert list(other.indexes) == ["lix"] and "only LIX applies" in other.notes[0]
    with pytest.raises(ValueError):
        readability.analyse("123 456", "it")


def test_text_units_and_language_guess():
    from engine.domains.arts.writing.text import guess_language, sentences, words

    assert sentences("Costa 3.5 euro. Davvero? Sì!\n\n# Titolo senza punto\nRiga\ndopo.\n\nSenza punto") == [
        "Costa 3.5 euro.", "Davvero?", "Sì!", "# Titolo senza punto", "Riga\ndopo.", "Senza punto"]
    assert words("don't well-known 42 l'amico") == ["don't", "well-known", "l'amico"]
    assert guess_language("il cane e il gatto sono nella casa con la mamma che non è qui " * 2) == "it"
    assert guess_language("the dog and the cat are in the house with the mother who is not here " * 2) == "en"
    assert guess_language("short") == ""


# --------------------------------------------------------------------------- #
# Manuscripts
# --------------------------------------------------------------------------- #

SCRIVX = """<?xml version="1.0" encoding="UTF-8"?>
<ScrivenerProject Version="2.0"><Binder>
<BinderItem UUID="D1" Type="DraftFolder"><Title>Draft</Title><Children>
 <BinderItem UUID="C1" Type="Folder"><Title>Chapter One</Title><Children>
   <BinderItem UUID="S1" Type="Text"><Title>Scene</Title></BinderItem></Children></BinderItem>
 <BinderItem UUID="C2" Type="Text"><Title>Chapter Two</Title></BinderItem>
</Children></BinderItem>
<BinderItem UUID="R1" Type="ResearchFolder"><Title>Research</Title><Children>
 <BinderItem UUID="X1" Type="Text"><Title>Notes</Title></BinderItem></Children></BinderItem>
</Binder></ScrivenerProject>"""


def _scrivener(tmp_path: Path) -> Path:
    project = tmp_path / "Novel.scriv"
    for key, text in (("S1", r"{\rtf1\ansi Anna walked in.\par She smiled.}"), ("C2", r"{\rtf1\ansi Marco left.}"),
                      ("X1", r"{\rtf1\ansi SECRET research}")):
        folder = project / "Files" / "Data" / key
        folder.mkdir(parents=True)
        (folder / "content.rtf").write_text(text, encoding="utf-8")
    (project / "Novel.scrivx").write_text(SCRIVX, encoding="utf-8")
    return project


def test_scrivener_draft_only(tmp_path):
    from engine.domains.arts.writing.manuscripts import load_manuscript

    manuscript = load_manuscript(_scrivener(tmp_path))
    assert manuscript.format == "Scrivener"
    assert [c.title for c in manuscript.chapters] == ["Chapter One", "Chapter Two"]
    assert manuscript.chapters[0].text == "Anna walked in.\nShe smiled."
    assert "SECRET" not in manuscript.text
    assert load_manuscript(tmp_path / "Novel.scriv" / "Novel.scrivx").chapters[1].text == "Marco left."
    old = tmp_path / "Old.scriv"                                     # Scrivener 2: Files/Docs/<ID>.rtf
    (old / "Files" / "Docs").mkdir(parents=True)
    (old / "Files" / "Docs" / "3.rtf").write_text(r"{\rtf1 Old text.}", encoding="utf-8")
    (old / "Old.scrivx").write_text(
        '<ScrivenerProject><Binder><BinderItem ID="0" Type="DraftFolder"><Children>'
        '<BinderItem ID="3" Type="Text"><Title>Uno</Title></BinderItem></Children></BinderItem></Binder>'
        "</ScrivenerProject>", encoding="utf-8")
    assert [(c.title, c.text) for c in load_manuscript(old).chapters] == [("Uno", "Old text.")]


def test_scrivener_xml_entities_refused(tmp_path):
    from engine.formats.common.safety import UnsafeDocument
    from engine.domains.arts.writing.manuscripts import load_manuscript

    project = tmp_path / "Bad.scriv"
    project.mkdir()
    (project / "Bad.scrivx").write_text('<!DOCTYPE x [<!ENTITY a "aaaa">]><ScrivenerProject/>', encoding="utf-8")
    with pytest.raises(UnsafeDocument):
        load_manuscript(project)


MSK_FILES = {
    "infos.txt": "Title:              My Book\nAuthor:             Me\n",
    "outline/0-Part-One/folder.txt": "title:              Part One\nID:                 1\ntype:               folder\n\n",
    "outline/0-Part-One/1-Second-scene.md": "title:              Second\nID:                 3\n\nTom waited.",
    "outline/0-Part-One/0-Opening.md": "title:              Opening\nID:                 2\ntype:               md\n\n"
                                       "Anna arrived.",
    "outline/1-Finale.md": "title:              Finale\nID:                 4\n\nThe end.",
    "characters/0-Anna.txt": "Name:               Anna\nID:                 0\n\n",
}


def test_manuskript_zip_and_folder(tmp_path):
    from engine.domains.arts.writing.manuscripts import load_manuscript

    zipped = tmp_path / "book.msk"
    with zipfile.ZipFile(zipped, "w") as archive:
        for name, text in MSK_FILES.items():
            archive.writestr(name, text)
    manuscript = load_manuscript(zipped)
    assert manuscript.title == "My Book" and manuscript.characters == ["Anna"]
    assert [(c.title, c.text) for c in manuscript.chapters] == [("Part One", "Anna arrived.\n\nTom waited."),
                                                                ("Finale", "The end.")]
    folder = tmp_path / "loose"
    for name, text in MSK_FILES.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text, encoding="utf-8")
    (tmp_path / "loose.msk").write_text("1", encoding="utf-8")
    assert load_manuscript(tmp_path / "loose.msk").text == manuscript.text


NWX2 = """<?xml version="1.0" encoding="utf-8"?>
<novelWriterXML appVersion="2.1" fileVersion="1.5">
<project><name>Test Novel</name><author>Me</author></project>
<content items="5">
<item handle="a000000000001" parent="None" root="a000000000001" order="0" type="ROOT" class="NOVEL"><name>Novel</name></item>
<item handle="b000000000002" parent="a000000000001" root="a000000000001" order="1" type="FILE" class="NOVEL" layout="DOCUMENT"><name>Two</name></item>
<item handle="b000000000001" parent="a000000000001" root="a000000000001" order="0" type="FILE" class="NOVEL" layout="DOCUMENT"><name>One</name></item>
<item handle="c000000000001" parent="None" root="c000000000001" order="1" type="ROOT" class="CHARACTER"><name>Characters</name></item>
<item handle="c000000000002" parent="c000000000001" root="c000000000001" order="0" type="FILE" class="CHARACTER" layout="NOTE"><name>Anna</name></item>
</content></novelWriterXML>"""


def test_novelwriter_projects(tmp_path):
    from engine.domains.arts.writing.manuscripts import load_manuscript

    root = tmp_path / "nw"
    (root / "content").mkdir(parents=True)
    (root / "nwProject.nwx").write_text(NWX2, encoding="utf-8")
    (root / "content" / "b000000000001.nwd").write_text(
        "%%~name: One\n## Chapter One\n\n% a comment\n@pov: Anna\nAnna opened the door.\n", encoding="utf-8")
    (root / "content" / "b000000000002.nwd").write_text("## Chapter Two\n\nMarco waited.\n", encoding="utf-8")
    (root / "content" / "c000000000002.nwd").write_text("# Anna\n\nCHARACTER NOTE\n", encoding="utf-8")
    manuscript = load_manuscript(root)
    assert manuscript.title == "Test Novel" and manuscript.format == "novelWriter"
    assert [(c.title, c.text) for c in manuscript.chapters] == [("Chapter One", "Anna opened the door."),
                                                                ("Chapter Two", "Marco waited.")]
    assert "CHARACTER NOTE" not in manuscript.text and "comment" not in manuscript.text
    old = tmp_path / "nw1"                                           # 1.x: child elements, no ## headings
    (old / "content").mkdir(parents=True)
    (old / "nwProject.nwx").write_text(
        "<novelWriterXML><project><name>Old</name></project><content>"
        '<item handle="r1"><parent>None</parent><type>ROOT</type><class>NOVEL</class><name>Novel</name></item>'
        '<item handle="f1"><parent>r1</parent><order>0</order><type>FILE</type><class>NOVEL</class>'
        "<name>Scene</name></item></content></novelWriterXML>", encoding="utf-8")
    (old / "content" / "f1.nwd").write_text("Text of the scene.", encoding="utf-8")
    assert [(c.title, c.text) for c in load_manuscript(old / "nwProject.nwx").chapters] == [
        ("Scene", "Text of the scene.")]


def test_plain_text_chapters_and_errors(tmp_path):
    from engine.domains.arts.writing.manuscripts import ManuscriptError, load_manuscript, manuscript_from, split_chapters

    chapters = split_chapters("Dedica.\n\nCapitolo 1\nUno.\n\nCAPITOLO II - Il ritorno\nDue.\n\nEpilogo\nFine.")
    assert [c.title for c in chapters] == ["(before the first chapter)", "Capitolo 1", "CAPITOLO II - Il ritorno",
                                           "Epilogo"]
    assert chapters[2].text == "Due."
    path = tmp_path / "novel.md"
    path.write_text(NOVEL, encoding="utf-8")
    assert [c.title for c in load_manuscript(path).chapters] == ["Chapter 1", "Chapter 2", "Chapter 3"]
    with pytest.raises(ManuscriptError):
        manuscript_from("")
    with pytest.raises(ManuscriptError):
        load_manuscript(tmp_path / "missing.md")
    (tmp_path / "empty_dir").mkdir()
    with pytest.raises(ManuscriptError):
        load_manuscript(tmp_path / "empty_dir")


# --------------------------------------------------------------------------- #
# Stats, goals, continuity
# --------------------------------------------------------------------------- #

def test_stats_and_goal():
    from engine.domains.arts.writing.manuscripts import Chapter
    from engine.domains.arts.writing.stats import goal, manuscript_stats, text_stats

    stats = text_stats("«Ciao» disse Anna. Poi andò via.\n\nFine.", "t", reading_wpm=2)
    assert (stats.words, stats.sentences, stats.paragraphs, stats.longest_sentence_words) == (7, 3, 2, 3)
    assert stats.characters == 39 and stats.cartelle == round(39 / 1800, 2) and stats.reading_minutes == 3.5
    assert stats.dialogue_share == round(len("«Ciao»") / 39, 3)
    result = manuscript_stats([Chapter("A", "uno due tre"), Chapter("B", "quattro cinque cinque cinque cinque")])
    assert result["total"]["words"] == 8 and [c["words"] for c in result["chapters"]] == [3, 5]
    assert result["chapter_spread"]["shortest"] == "A" and result["repeated_words"][0] == ("cinque", 4)
    assert result["lexical_variety"] == round(5 / 8, 3)
    planned = goal(30_000, 50_000, date(2026, 10, 19), today=date(2026, 10, 10))
    assert planned["remaining_words"] == 20_000 and planned["days_left"] == 10 and planned["words_per_day"] == 2000
    assert goal(60_000, 50_000)["percent_done"] == 100.0
    assert goal(1, 10, date(2026, 1, 1), today=date(2026, 2, 1))["words_per_day"] is None
    with pytest.raises(ValueError):
        goal(1, 0)


def test_continuity_report():
    from engine.domains.arts.writing.continuity import check
    from engine.domains.arts.writing.manuscripts import split_chapters

    report = check(split_chapters(NOVEL))
    issues = {(i["kind"], i["severity"]): i for i in report["issues"]}
    assert "Katharine" in issues[("name_variant", "error")]["message"]
    assert issues[("age", "error")]["chapters"] == [1, 3]                     # 34 and 36 in the same year
    assert issues[("look", "error")]["message"] == "Tom's eyes: blue (chapter 1); green (chapter 2)"
    assert '"31 April 2025"' in issues[("date_invalid", "error")]["message"]
    # 10 March 2025 was a Monday, not a Tuesday (computed); 3 March 2025 really was a Monday
    weekday = issues[("weekday", "error")]["message"]
    assert "Tuesday 10 March 2025" in weekday and "Monday" in weekday and "3 March" not in weekday
    assert issues[("timeline_back", "check")]["chapters"] == [2, 3]
    assert [t["date"] for t in report["timeline"]][:3] == ["2025-03-03", "2025-03-10", "2025-03-01"]
    places = {name for name, _count, _chapters in report["entities"]["place"]}
    assert places == {"Bologna", "Milan"} and report["entities"]["person"][0][0] == "Katherine"


def test_continuity_italian_birth_years_and_quiet_text():
    from engine.domains.arts.writing.continuity import check
    from engine.domains.arts.writing.manuscripts import Chapter

    chapters = [Chapter("1", "Nel 1990 la vita era semplice. Marco Bianchi, nato nel 1960, guardava il mare. "
                             "Marco aveva 30 anni e gli occhi verdi."),
                Chapter("2", "Nel 2000 tutto cambiò. Marco aveva 45 anni. Marco aveva gli occhi verdi.")]
    report = check(chapters)
    ages = [i for i in report["issues"] if i["kind"] == "age"]
    assert len(ages) == 1 and ages[0]["severity"] == "error" and "45 years old in 2000" in ages[0]["message"]
    assert not [i for i in report["issues"] if i["kind"] == "look"]
    calm = check([Chapter("1", "Anna arrived in Rome. Anna smiled."), Chapter("2", "Anna left Rome.")])
    assert calm["issues"] == []


# --------------------------------------------------------------------------- #
# Proofing
# --------------------------------------------------------------------------- #

def test_style_findings():
    from engine.domains.arts.writing.proofing import style_findings

    text = ("Non so perchè sia venuto , ed poi è andato via. Il il cane abbaia.  Due spazi. Ad esempio va bene.\n"
            "He could of done it alot. «Uno» e “due”.")
    kinds = [(f.kind, f.line) for f in style_findings(text)]
    for expected in (("accent", 1), ("space_before_punctuation", 1), ("euphonic_d", 1), ("doubled_word", 1),
                     ("multiple_spaces", 1), ("grammar", 2)):
        assert expected in kinds, expected
    assert ("euphonic_d", 1) in kinds and sum(k == "euphonic_d" for k, _ in kinds) == 1     # "Ad esempio" is fine
    assert any(f.kind == "mixed_quotes" for f in style_findings(text))
    long = " ".join(["parola"] * 45) + "."
    assert [f.kind for f in style_findings(long, "it", long_sentence_words=40)].count("long_sentence") == 1


def test_languagetool_and_hunspell_mocked(tmp_path, monkeypatch):
    from engine.formats.common import programs as format_programs
    from engine.domains.arts.writing import proofing

    calls = []
    output = ("Expected text language: Italian\n" + json.dumps({"matches": [{
        "message": "Possibile errore", "offset": 4, "length": 3, "replacements": [{"value": "uno"}, {"value": "due"}],
        "rule": {"id": "IT_RULE", "category": {"name": "Grammatica"}}}]}))

    def fake_run(command, work, **kwargs):
        calls.append(command)
        return output if "--json" in command else "Mrco\nMrco\nBolgna\n"

    monkeypatch.setattr(format_programs, "run_program", fake_run)
    found = proofing.languagetool_check("Ciao xyz mondo.\nAltro.", "it", ["/usr/bin/java", "-jar", "/opt/lt/x.jar"])
    assert calls[0][-4:] == ["-l", "it", "--json", calls[0][-1]]
    assert found[0].to_dict() == {"source": "languagetool", "kind": "Grammatica (IT_RULE)", "line": 1,
                                  "message": "Possibile errore", "excerpt": "Ciao xyz mondo. Altro.",
                                  "suggestion": "uno | due"}
    with pytest.raises(ValueError):
        proofing.parse_languagetool("no json here", "")
    folder = tmp_path / "dicts"
    folder.mkdir()
    (folder / "it_IT.dic").write_text("1\nciao\n", encoding="utf-8")
    (folder / "it_IT.aff").write_text("SET UTF-8\n", encoding="utf-8")
    monkeypatch.setattr(proofing, "HUNSPELL_DIRS", (str(tmp_path / "none"), str(folder)))
    dictionary = proofing.find_dictionary("it")
    assert dictionary == folder / "it_IT.dic" and proofing.find_dictionary("fr") is None
    words = proofing.hunspell_check("Mrco va a Bolgna.", dictionary, "/usr/bin/hunspell")
    assert [f.message.split('"')[1] for f in words] == ["Mrco", "Bolgna"] and calls[-1][-2] == "-l"


def test_find_languagetool(tmp_path, monkeypatch):
    from engine.core.platform import program_paths
    from engine.domains.arts.writing import proofing

    jar = tmp_path / "opt" / "LanguageTool-6.6" / proofing.LT_JAR
    jar.parent.mkdir(parents=True)
    jar.write_text("x", encoding="utf-8")
    monkeypatch.setattr(proofing, "LT_DIRS", (str(tmp_path / "opt"),))
    monkeypatch.setattr(program_paths, "which", lambda name: "/usr/bin/java" if name == "java" else None)
    assert proofing.find_languagetool() == ["/usr/bin/java", "-jar", str(jar)]
    monkeypatch.setattr(proofing, "LT_DIRS", (str(tmp_path / "nothing"),))
    assert proofing.find_languagetool() == []


# --------------------------------------------------------------------------- #
# Publishing
# --------------------------------------------------------------------------- #

def test_isbn():
    from engine.domains.arts.writing.publishing import PublishingError, is_valid_isbn, isbn13

    assert is_valid_isbn("978-0-306-40615-7") and is_valid_isbn("0-306-40615-2") and is_valid_isbn("0-8044-2957-X")
    assert not is_valid_isbn("978-0-306-40615-8") and not is_valid_isbn("12345")
    assert isbn13("0-306-40615-2") == "9780306406157"
    with pytest.raises(PublishingError):
        isbn13("978-0-306-40615-8")


def test_epub_build_structure_and_read_back(tmp_path):
    from engine.knowledge.loaders.documents import load_epub_document
    from engine.domains.arts.writing.manuscripts import Chapter
    from engine.domains.arts.writing.publishing import BookMeta, PublishingError, build_epub, check_epub_structure

    cover = tmp_path / "cover.png"
    cover.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 20)
    target = tmp_path / "book.epub"
    chapters = [Chapter("Uno", "Primo *paragrafo* & altro.\n\n***\n\nSecondo **forte**."), Chapter("Due", "Fine.")]
    build_epub(chapters, BookMeta("Il libro", "Anna Rossi", "it", isbn="0-306-40615-2"), target, cover)
    assert check_epub_structure(target) == []
    with zipfile.ZipFile(target) as book:
        first = book.infolist()[0]
        assert first.filename == "mimetype" and first.compress_type == zipfile.ZIP_STORED
        opf = book.read("OEBPS/content.opf").decode()
        assert "urn:isbn:9780306406157" in opf and 'properties="cover-image"' in opf and "dcterms:modified" in opf
        chapter = book.read("OEBPS/chapter-001.xhtml").decode()
        assert "<em>paragrafo</em> &amp; altro" in chapter and 'class="scene-break"' in chapter
        ET.fromstring(chapter.split("\n", 2)[2])                      # well-formed XHTML (after the doctype)
    document = load_epub_document(target)
    text = "\n".join(section.text for section in document.sections)
    assert "Primo" in text and "Fine." in text
    with pytest.raises(PublishingError):
        build_epub(chapters, BookMeta("x"), target)                   # never over an existing file
    broken = tmp_path / "broken.epub"
    with zipfile.ZipFile(broken, "w", zipfile.ZIP_DEFLATED) as book:
        book.writestr("META-INF/container.xml", "<container/>")
    problems = check_epub_structure(broken)
    assert "'mimetype' is not the first file" in problems


def test_epubcheck_json():
    from engine.domains.arts.writing.publishing import parse_epubcheck_json

    report = parse_epubcheck_json(json.dumps({"messages": [
        {"severity": "ERROR", "ID": "RSC-005", "message": "Error while parsing", "locations": [{"path": "a.xhtml",
                                                                                                "line": 3}]},
        {"severity": "USAGE", "ID": "X", "message": "info"}]}))
    assert report["valid"] is False and report["counts"] == {"ERROR": 1, "USAGE": 1}
    assert report["messages"] == ["ERROR RSC-005: Error while parsing (a.xhtml:3)"]
    assert parse_epubcheck_json('{"messages": []}')["valid"] is True


def test_nitf_and_newsml():
    from engine.domains.arts.writing.publishing import NewsStory, PublishingError, newsml_item, nitf_document

    story = NewsStory("Titolo & co", "Primo paragrafo.\n\nSecondo\nparagrafo.", subheadline="Sotto", byline="M. C.",
                      city="Roma", date="2025-03-03T10:00:00+01:00", abstract="Sintesi", keywords=["cronaca"])
    nitf = ET.fromstring(nitf_document(story).split("\n", 1)[1])
    assert nitf.find("body/body.head/hedline/hl1").text == "Titolo & co"
    assert [p.text for p in nitf.findall("body/body.content/p")] == ["Primo paragrafo.", "Secondo paragrafo."]
    assert nitf.find("head/docdata/date.issue").get("norm") == "20250303T100000+0100"
    assert nitf.find("body/body.head/dateline/location/city").text == "Roma"
    news = ET.fromstring(newsml_item(story).split("\n", 1)[1])
    ns = {"n": "http://iptc.org/std/nar/2006-10-01/", "h": "http://www.w3.org/1999/xhtml"}
    assert news.tag == "{http://iptc.org/std/nar/2006-10-01/}newsItem" and news.get("standard") == "NewsML-G2"
    assert news.find("n:contentMeta/n:headline", ns).text == "Titolo & co"
    assert len(news.findall(".//h:p", ns)) == 2
    with pytest.raises(PublishingError):
        nitf_document(NewsStory("x", "y", date="yesterday"))


def test_onix():
    from engine.domains.arts.writing.publishing import OnixProduct, PublishingError, onix_message

    xml = onix_message(OnixProduct("Il libro", "0-306-40615-2", [("Anna Rossi", "autore"), ("Bob", "translator")],
                                   form="ebook", pages=200, subjects=["FBA"], description="Una storia.",
                                   publisher="Editore", publication_date="2026-11-01", price=9.99))
    root = ET.fromstring(xml.split("\n", 1)[1])
    ns = {"o": "http://ns.editeur.org/onix/3.0/reference"}
    assert root.get("release") == "3.0"
    product = root.find("o:Product", ns)
    assert product.find("o:ProductIdentifier/o:IDValue", ns).text == "9780306406157"
    assert product.find("o:DescriptiveDetail/o:ProductForm", ns).text == "ED"
    assert product.find("o:DescriptiveDetail/o:ProductFormDetail", ns).text == "E101"
    assert [c.find("o:ContributorRole", ns).text for c in product.findall("o:DescriptiveDetail/o:Contributor", ns)] \
        == ["A01", "B06"]
    assert product.find("o:DescriptiveDetail/o:Language/o:LanguageCode", ns).text == "ita"
    assert product.find("o:PublishingDetail/o:PublishingDate/o:Date", ns).text == "20261101"
    assert product.find("o:ProductSupply/o:SupplyDetail/o:Price/o:PriceAmount", ns).text == "9.99"
    order = [child.tag.split("}")[1] for child in product]
    assert order == ["RecordReference", "NotificationType", "ProductIdentifier", "DescriptiveDetail",
                     "CollateralDetail", "PublishingDetail", "ProductSupply"]
    for bad in (OnixProduct("x", "978-0-306-40615-8"), OnixProduct("x", "9780306406157", [("A", "cook")]),
                OnixProduct("x", "9780306406157", publication_date="1/11/2026")):
        with pytest.raises(PublishingError):
            onix_message(bad)


# --------------------------------------------------------------------------- #
# Headlines, transcripts, conversions, WordPress
# --------------------------------------------------------------------------- #

def test_headlines():
    from engine.domains.arts.writing.headlines import compare, measure

    report = measure("Il killer di Roma: NON crederai cosa ha fatto!", keyword="Roma", limit=40, news=True)
    warnings = " | ".join(report.warnings)
    assert report.characters == 46 and not report.fits_limit and report.keyword_at == 13
    assert "presumes guilt" in warnings and "capitals" in warnings and "exclamation" in warnings
    result = compare(["Rome approves the new budget", "Rome approves the new budget today",
                      "Budget: what changes for families in Rome"], keyword="budget")
    texts = [v["text"] for v in result["variants"]]
    assert texts[:2] == ["Budget: what changes for families in Rome", "Rome approves the new budget"] and "not a real A/B alternative" in \
        " ".join(result["variants"][-1]["warnings"])
    with pytest.raises(ValueError):
        compare(["  "])


def test_transcripts():
    from engine.domains.arts.writing.transcripts import edit_transcript, parse_transcript, render

    srt = ("1\n00:00:01,000 --> 00:00:03,000\nSPEAKER_00: Ehm, why did you start?\n\n"
           "2\n00:00:03,500 --> 00:00:06,000\nSPEAKER_01: I I started because, uh, I loved it.\n\n"
           "3\n00:01:06,000 --> 00:01:08,000\nAnd I still do.\n")
    turns = parse_transcript(srt)
    assert [(t.speaker, t.start_ms) for t in turns] == [("SPEAKER_00", 1000), ("SPEAKER_01", 3500),
                                                        ("SPEAKER_01", 66000)]
    verbatim, report = edit_transcript(turns, {"SPEAKER_00": "Interviewer", "SPEAKER_01": "Anna"})
    assert report.merged == 1 and report.fillers_removed == 0 and "uh," in verbatim[1].text   # verbatim by default
    cleaned, report = edit_transcript(turns, {"SPEAKER_00": "Interviewer", "SPEAKER_01": "Anna"}, clean=True)
    assert (report.fillers_removed, report.stutters_removed) == (2, 1)
    assert cleaned[0].text == "Why did you start?" and cleaned[1].text == "I started because I loved it. And I still do."
    text = render(cleaned, "qa", title="Intervista")
    assert text.splitlines()[2] == "**Q:** [00:00:01] Why did you start?"
    assert "**A (Anna):** [00:00:03] I started" in text
    assert render(cleaned, "script", timestamps=False).startswith("INTERVIEWER: Why")
    vtt = "WEBVTT\n\n00:00.000 --> 00:02.000\n<v Marco>Ciao a tutti.</v>\n"
    assert parse_transcript(vtt)[0].speaker == "Marco"
    plain = parse_transcript("[00:01:02] Marco: Ciao.\ncontinua qui\n**Anna:** Salve.")
    assert [(t.speaker, t.text, t.start_ms) for t in plain] == [("Marco", "Ciao. continua qui", 62000),
                                                                ("Anna", "Salve.", None)]


def test_transcript_stamp_fractions():
    from engine.domains.arts.writing.transcripts import _stamp_ms, parse_transcript

    # a short fraction is tenths / hundredths of a second, never a further clock field
    assert _stamp_ms("01:02.5") == 62500 and _stamp_ms("01:02.50") == 62500 and _stamp_ms("01:02,500") == 62500
    assert _stamp_ms("1:02:03") == 3723000 and _stamp_ms("1:02:03.4") == 3723400
    assert parse_transcript("[00:01.5] Marco: Ciao.")[0].start_ms == 1500


def test_conversion_choice():
    from engine.domains.arts.writing.convert import ConversionUnavailable, can_convert, choose_program

    everything = {"pandoc": True, "libreoffice": True, "calibre": True}
    assert choose_program(Path("a.md"), "docx", everything) == "pandoc"
    assert choose_program(Path("a.docx"), "pdf", everything) == "libreoffice"
    assert choose_program(Path("a.epub"), "mobi", everything) == "calibre"
    assert choose_program(Path("a.epub"), "pdf", {"calibre": True}) == "calibre"
    assert choose_program(Path("a.md"), "epub", {"pandoc": True}) == "pandoc"
    assert choose_program(Path("a.doc"), "docx", everything) == "libreoffice"
    with pytest.raises(ConversionUnavailable, match="calibre"):
        choose_program(Path("a.epub"), "azw3", {"pandoc": True})
    with pytest.raises(ConversionUnavailable, match="no converter"):
        choose_program(Path("a.xyz"), "docx", everything)
    assert not can_convert("pandoc", Path("a.md"), "pdf")


def test_real_pandoc_conversion_when_installed(tmp_path):
    from engine.domains.arts.writing.convert import convert, find_pandoc

    settings = SimpleNamespace(agent=SimpleNamespace(
        python_executable=Path("/home/user/miniforge3/envs/chatbot_agent/bin/python")))
    if not find_pandoc(settings):
        pytest.skip("Pandoc is not installed here")
    source = tmp_path / "a.md"
    source.write_text("# Titolo\n\nTesto *in corsivo*.\n", encoding="utf-8")
    target = convert(source, tmp_path / "out" / "a.html", "pandoc", settings)
    assert "<em>in corsivo</em>" in target.read_text(encoding="utf-8")
    assert source.read_text(encoding="utf-8").startswith("# Titolo")
    with pytest.raises(ValueError):
        convert(source, target, "pandoc", settings)                   # never over an existing file


def test_wordpress_request():
    from engine.domains.arts.writing.wordpress import Post, WordPressError, auth_header, create_post, endpoint, payload

    assert endpoint("https://example.org/blog/") == "https://example.org/blog/wp-json/wp/v2/posts"
    assert endpoint("http://localhost:8080") == "http://localhost:8080/wp-json/wp/v2/posts"
    for bad in ("http://example.org", "example.org", ""):
        with pytest.raises(WordPressError):
            endpoint(bad)
    with pytest.raises(WordPressError):
        payload(Post("t", "<p>x</p>", "future"))
    assert payload(Post("t", "<p>x</p>")) == {"title": "t", "content": "<p>x</p>", "status": "draft"}
    assert auth_header("me", "ab cd") == "Basic bWU6YWIgY2Q="

    class Response:
        def __init__(self, status, data):
            self.status_code, self._data = status, data

        def json(self):
            return self._data

    class Client:
        def __init__(self, response):
            self.response, self.sent = response, []

        async def post(self, url, json=None, headers=None):
            self.sent.append((url, json, headers))
            return self.response

    client = Client(Response(201, {"id": 7, "status": "draft", "link": "https://example.org/?p=7"}))
    created = asyncio.run(create_post("https://example.org", "me", "pw", Post("T", "<p>x</p>"), client))
    assert created == {"id": 7, "status": "draft", "link": "https://example.org/?p=7"}
    assert client.sent[0][2]["Authorization"].startswith("Basic ") and client.sent[0][1]["status"] == "draft"
    refused = Client(Response(401, {"message": "Sorry, you are not allowed"}))
    with pytest.raises(WordPressError, match="HTTP 401"):
        asyncio.run(create_post("https://example.org", "me", "pw", Post("T", "x"), refused))
