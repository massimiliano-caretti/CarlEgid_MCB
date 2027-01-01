"""
engine/domains/humanities/translation: the formats (read, apply, write back in their own shape), the placeholder protection and checks,
translation memories (match scores, TMX, alignment, pre-translation), term bases (TBX / CSV), QA, back-translation
spot check, CarlEgid's own catalogues and the machine-translation wrapper. Small real fixtures; expected values
computed by hand or by an independent reader (Python's gettext for MO, python-docx / openpyxl / python-pptx for the
Office documents).
"""

from __future__ import annotations

import gettext as stdlib_gettext
import io
import json
import zipfile
from pathlib import Path

import pytest

from engine.domains.humanities.translation import formats, memory, placeholders, qa, terms
from engine.domains.humanities.translation.units import TranslationFormatError

PO = '''# Translation of the app
# Copyright

msgid ""
msgstr ""
"Content-Type: text/plain; charset=UTF-8\\n"
"Plural-Forms: nplurals=2; plural=(n != 1);\\n"

#. greeting on the home page
#: app.py:10
msgid "Hello %s, you have <b>%d</b> new messages"
msgstr ""

#, fuzzy
msgctxt "menu"
msgid "Open"
msgstr "Apri"

msgid "Save"
msgstr "Salva"

msgid "One file"
msgid_plural "%d files"
msgstr[0] ""
msgstr[1] ""

#~ msgid "Old"
#~ msgstr "Vecchio"
'''


def _write(folder: Path, name: str, text: str | bytes) -> Path:
    path = folder / name
    path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
    return path


# --------------------------------------------------------------------------- #
# Placeholders
# --------------------------------------------------------------------------- #

def test_placeholder_tokens_protect_restore():
    text = "Hi %1$s, <b>{count}</b> files &amp; %d%% done\\n {{user}} ${x} %{y} %L1 @string/app_name"
    found = placeholders.tokens(text)
    assert found == ["%1$s", "<b>", "{count}", "</b>", "&amp;", "%d", "%%", "\\n", "{{user}}", "${x}", "%{y}",
                     "%L1", "@string/app_name"]
    masked, tokens = placeholders.protect(text)
    assert "%" not in masked and "<b>" not in masked and masked.count("⟦") == len(found)
    restored, lost = placeholders.restore(masked.replace("⟦ 3 ⟧", "⟦3⟧"), tokens)
    assert restored == text and lost == []
    restored, lost = placeholders.restore(masked.replace("⟦6⟧", ""), tokens)
    assert lost == ["%d"]
    assert placeholders.tokens("50% di sconto, 100 % off") == []                 # no space flag: not printf


def test_placeholder_checks():
    assert placeholders.check("Hello %s", "Ciao %s") == []
    assert placeholders.check("Hello %s", "Ciao") == ["missing in the target: %s"]
    assert placeholders.check("Hi", "Ciao {name}") == ["not in the source: {name}"]
    assert "order of the non-positional" in placeholders.check("%s of %d", "%d di %s")[0]
    assert placeholders.check("%1$s of %2$d", "%2$d di %1$s") == []              # positional may move
    assert placeholders.check('<a href="x">link</a>', '<a href="y" title="t">collegamento</a>') == []
    assert "crossed" in placeholders.check("<b><i>x</i></b>", "<b><i>x</b></i>")[0]
    assert placeholders.check("{count, plural, one {# file} other {# files}}",
                              "{count, plural, one {# file} other {# file}}") == []
    assert placeholders.word_count("Hello %s, <b>world</b>!") == 2
    assert placeholders.word_count("你好世界") == 4


# --------------------------------------------------------------------------- #
# gettext
# --------------------------------------------------------------------------- #

def test_po_read_apply_write_and_mo(tmp_path):
    catalogue = formats.read(_write(tmp_path, "app.pot", PO))
    keys = [u.key for u in catalogue.units]
    assert keys == ["Hello %s, you have <b>%d</b> new messages", "[menu] Open", "Save", "One file"]
    hello, open_, save, plural = catalogue.units
    assert hello.note == "greeting on the home page" and hello.context == "app.py:10"
    assert open_.draft and save.translated and not save.draft and plural.plural["other"] == "%d files"
    stats = catalogue.stats()
    assert (stats["units"], stats["translated"], stats["drafts_to_review"]) == (4, 2, 1)
    report = formats.apply(catalogue, {hello.key: "Ciao %s, hai <b>%d</b> nuovi messaggi",
                                       "One file": {"one": "Un file", "other": "%d file"}}, draft=True)
    assert report == {"applied": 2, "unknown_keys": [], "placeholder_problems": {}}
    formats.apply(catalogue, {"[menu] Open": "Apri"}, draft=False)                # the user approved it
    written = formats.write(catalogue, tmp_path / "out", "app", "it", compile_mo=True)
    po = written[0].read_text(encoding="utf-8")
    assert written[0].name == "app_it.po" and '"Language: it\\n"' in po
    assert '#, fuzzy\nmsgid "Hello %s' in po and '#, fuzzy\nmsgctxt "menu"' not in po
    assert 'msgstr[1] "%d file"' in po and '#~ msgid "Old"' in po and po.startswith("# Translation of the app")
    again = formats.read(written[0])
    assert [u.draft for u in again.units] == [True, False, False, True]
    # MO: reviewed entries only, read back by Python's own gettext
    mo = written[1].read_bytes()
    translations = stdlib_gettext.GNUTranslations(io.BytesIO(mo))
    assert translations.pgettext("menu", "Open") == "Apri" and translations.gettext("Save") == "Salva"
    assert translations.gettext("Hello %s, you have <b>%d</b> new messages").startswith("Hello")   # draft: not in MO
    assert [u.key for u in formats.read(written[1]).units] == ["Save", "[menu] Open"]


def test_po_errors_and_read_only(tmp_path):
    with pytest.raises(TranslationFormatError, match="line 1"):
        formats.read(_write(tmp_path, "bad.po", "garbage line\n"))
    mo = formats.read(_write(tmp_path, "x.po", PO))
    formats.apply(mo, {"Save": "Salva"}, False)
    mo_path = formats.write(mo, tmp_path, "x", "it", compile_mo=True)[1]
    with pytest.raises(TranslationFormatError, match="read only"):
        formats.write(formats.read(mo_path), tmp_path, "x", "it")


# --------------------------------------------------------------------------- #
# XML formats
# --------------------------------------------------------------------------- #

XLIFF12 = '''<?xml version="1.0" encoding="UTF-8"?>
<xliff version="1.2" xmlns="urn:oasis:names:tc:xliff:document:1.2">
 <file original="ui.txt" source-language="en" target-language="it" datatype="plaintext">
  <body>
   <trans-unit id="1" maxwidth="12" size-unit="char"><source>Save <g id="b">all</g> files</source></trans-unit>
   <trans-unit id="2"><source>Cancel</source><target state="translated">Annulla</target><note>button</note></trans-unit>
   <trans-unit id="3" translate="no"><source>CarlEgid</source></trans-unit>
  </body>
 </file>
</xliff>
'''


def test_xliff12_inline_markup_and_draft_state(tmp_path):
    catalogue = formats.read(_write(tmp_path, "ui.xlf", XLIFF12))
    first = catalogue.units[0]
    assert first.source == 'Save <g id="b">all</g> files' and first.max_length == 12
    assert catalogue.units[1].target == "Annulla" and catalogue.units[1].note == "button"
    assert not catalogue.units[2].translatable and catalogue.stats()["units"] == 2
    report = formats.apply(catalogue, {"1": 'Salva <g id="b">tutti</g> i file'}, draft=True)
    assert report["placeholder_problems"] == {}
    output = formats.write(catalogue, tmp_path / "out", "ui", "it")[0]
    text = output.read_text(encoding="utf-8")
    assert "ns0" not in text and '<g id="b">tutti</g>' in text
    assert 'state="needs-review-translation"' in text and 'state-qualifier="leveraged-mt"' in text
    again = formats.read(output)
    assert again.units[0].draft and again.units[0].target == 'Salva <g id="b">tutti</g> i file'
    assert not again.units[1].draft
    formats.apply(again, {"1": "Salva & chiudi"}, draft=False)                    # not XML: written as text
    final = formats.read(formats.write(again, tmp_path / "out", "ui", "it")[0])
    assert final.units[0].target == "Salva &amp; chiudi" and not final.units[0].draft


def test_xliff2_segments_and_substate(tmp_path):
    data = '''<xliff xmlns="urn:oasis:names:tc:xliff:document:2.0" version="2.0" srcLang="en" trgLang="de">
 <file id="f1"><unit id="u1"><segment id="s1"><source>Hello <ph id="1"/></source></segment>
 <segment id="s2"><source>Bye</source><target>Tschüss</target></segment></unit></file></xliff>'''
    catalogue = formats.read(_write(tmp_path, "a.xliff", data))
    assert [u.key for u in catalogue.units] == ["u1/s1", "u1/s2"] and catalogue.target_language == "de"
    assert catalogue.units[0].source == 'Hello <ph id="1"/>'
    formats.apply(catalogue, {"u1/s1": 'Hallo <ph id="1"/>'}, draft=True)
    text = formats.write(catalogue, tmp_path, "a", "de")[0].read_text(encoding="utf-8")
    assert 'subState="carlegid:draft"' in text and 'state="initial"' in text and "ns0" not in text


def test_sdlxliff_segments_read_only(tmp_path):
    data = '''<xliff version="1.2" xmlns="urn:oasis:names:tc:xliff:document:1.2"
 xmlns:sdl="http://sdl.com/FileTypes/SdlXliff/1.0"><file source-language="en-US" target-language="it-IT"><body>
 <trans-unit id="a1"><source>One. Two.</source><seg-source><mrk mtype="seg" mid="1">One.</mrk>
 <mrk mtype="seg" mid="2">Two.</mrk></seg-source><target><mrk mtype="seg" mid="1">Uno.</mrk></target>
 </trans-unit></body></file></xliff>'''
    catalogue = formats.read(_write(tmp_path, "job.sdlxliff", data))
    assert [(u.key, u.source, u.target) for u in catalogue.units] == [("a1/1", "One.", "Uno."), ("a1/2", "Two.", None)]
    with pytest.raises(TranslationFormatError, match="read only"):
        formats.write(catalogue, tmp_path, "job", "it")
    exported = formats.export_xliff(catalogue, tmp_path, "job", "en", "it")
    assert [u.key for u in formats.read(exported).units] == ["a1/1", "a1/2"]


def test_xml_entities_refused(tmp_path):
    bomb = '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><xliff version="1.2"><file/></xliff>'
    with pytest.raises(ValueError, match="entity"):
        formats.read(_write(tmp_path, "bomb.xlf", bomb))


def test_qt_ts_unfinished_and_numerus(tmp_path):
    data = '''<?xml version="1.0" encoding="utf-8"?><!DOCTYPE TS><TS version="2.1" language="it_IT">
<context><name>Main</name>
<message><source>&amp;File</source><translation type="unfinished"></translation></message>
<message numerus="yes"><source>%n file(s)</source><translation><numerusform>%n file</numerusform><numerusform>%n file</numerusform></translation></message>
</context></TS>'''
    catalogue = formats.read(_write(tmp_path, "app_it.ts", data))
    assert catalogue.format == "qt" and [u.key for u in catalogue.units] == ["Main::&File", "Main::%n file(s)"]
    assert catalogue.units[1].target_plural == {"0": "%n file", "1": "%n file"}
    formats.apply(catalogue, {"Main::&File": "&File"}, draft=False)
    text = formats.write(catalogue, tmp_path / "o", "app", "it_IT")[0].read_text(encoding="utf-8")
    assert "<translation>&amp;File</translation>" in text and "<!DOCTYPE TS>" in text
    with pytest.raises(TranslationFormatError, match="TypeScript"):
        formats.read(_write(tmp_path, "main.ts", "export const x = 1;\n"))


ANDROID = '''<?xml version="1.0" encoding="utf-8"?>
<resources xmlns:xliff="urn:oasis:names:tc:xliff:document:1.2">
    <!-- the app name -->
    <string name="app_name" translatable="false">CarlEgid</string>
    <string name="welcome">Welcome <xliff:g id="name">%1$s</xliff:g>!</string>
    <string name="later">Later</string>
    <plurals name="files"><item quantity="one">%d file</item><item quantity="other">%d files</item></plurals>
    <string-array name="days"><item>Monday</item><item>Tuesday</item></string-array>
</resources>
'''


def test_android_strings_namespaces_escapes_plurals(tmp_path):
    catalogue = formats.read(_write(tmp_path, "strings.xml", ANDROID))
    assert catalogue.format == "android" and not catalogue.bilingual
    assert [u.key for u in catalogue.translatable()] == ["welcome", "later", "files", "days[0]", "days[1]"]
    assert catalogue.units[1].source == 'Welcome <xliff:g id="name">%1$s</xliff:g>!'
    formats.apply(catalogue, {"welcome": "Benvenuto <xliff:g id=\"name\">%1$s</xliff:g>! L'app",
                              "files": {"one": "%d file", "other": "%d file"},
                              "days[0]": "Lunedì", "days[1]": "Martedì"}, draft=True)
    output = formats.write(catalogue, tmp_path / "out", "strings", "it")[0]
    assert output.name == "strings_it_DRAFT.xml"                                  # no state in the format
    text = output.read_text(encoding="utf-8")
    assert 'xmlns:xliff="urn:oasis:names:tc:xliff:document:1.2"' in text
    assert "<xliff:g id=\"name\">%1$s</xliff:g>! L\\'app" in text
    assert "app_name" not in text and 'name="later"' not in text                 # not translated: left out
    assert "<item>Lunedì</item>" in text and '<item quantity="other">%d file</item>' in text
    kept = formats.write(catalogue, tmp_path / "out", "strings", "it", keep_untranslated=True)[0]
    assert 'name="later">Later<' in kept.read_text(encoding="utf-8")


# --------------------------------------------------------------------------- #
# Key / value formats
# --------------------------------------------------------------------------- #

def test_ios_strings_utf16_and_xcstrings(tmp_path):
    strings = '/* Title of the main window */\n"main.title" = "Hello \\"world\\"";\n// a button\n"ok" = "OK";\n'
    catalogue = formats.read(_write(tmp_path, "Localizable.strings", strings.encode("utf-16")))
    assert [(u.key, u.source, u.note) for u in catalogue.units] == [
        ("main.title", 'Hello "world"', "Title of the main window"), ("ok", "OK", "a button")]
    formats.apply(catalogue, {"main.title": 'Ciao "mondo"'}, draft=False)
    text = formats.write(catalogue, tmp_path, "Localizable", "it")[0].read_text(encoding="utf-8")
    assert '"main.title" = "Ciao \\"mondo\\"";' in text and '"ok"' not in text
    xc = {"sourceLanguage": "en", "version": "1.0", "strings": {
        "Hello": {"comment": "greeting", "localizations": {"it": {"stringUnit": {"state": "translated",
                                                                                 "value": "Ciao"}}}},
        "%lld items": {"localizations": {"en": {"variations": {"plural": {
            "one": {"stringUnit": {"state": "translated", "value": "%lld item"}},
            "other": {"stringUnit": {"state": "translated", "value": "%lld items"}}}}}}}}}
    catalogue = formats.read(_write(tmp_path, "Localizable.xcstrings", json.dumps(xc)))
    assert catalogue.target_language == "it" and catalogue.units[0].target == "Ciao"
    assert catalogue.units[1].plural == {"one": "%lld item", "other": "%lld items"}
    formats.apply(catalogue, {"%lld items": {"one": "%lld elemento", "other": "%lld elementi"}}, draft=True)
    document = json.loads(formats.write(catalogue, tmp_path, "Localizable", "it")[0].read_text(encoding="utf-8"))
    unit = document["strings"]["%lld items"]["localizations"]["it"]["variations"]["plural"]["other"]["stringUnit"]
    assert unit == {"state": "needs_review", "value": "%lld elementi"}


def test_json_yaml_properties(tmp_path):
    catalogue = formats.read(_write(tmp_path, "en.json", json.dumps(
        {"menu": {"open": "Open {file}", "items": ["One", "Two"]}, "count": 3})))
    assert [u.key for u in catalogue.units] == ["menu.open", "menu.items[0]", "menu.items[1]"]
    formats.apply(catalogue, {"menu.open": "Apri {file}", "menu.items[0]": "Uno", "menu.items[1]": "Due"}, False)
    data = json.loads(formats.write(catalogue, tmp_path, "en", "it")[0].read_text(encoding="utf-8"))
    assert data == {"menu": {"open": "Apri {file}", "items": ["Uno", "Due"]}, "count": 3}
    rails = formats.read(_write(tmp_path, "en.yml", "en:\n  hello: Hello\n  bye: Goodbye\n"))
    assert rails.source_language == "en" and [u.key for u in rails.units] == ["hello", "bye"]
    formats.apply(rails, {"hello": "Ciao"}, False)
    written = formats.write(rails, tmp_path, "en", "it")[0]
    assert written.suffix == ".yml" and written.read_text(encoding="utf-8") == "it:\n  hello: Ciao\n"
    props = formats.read(_write(tmp_path, "messages.properties",
                                "# greeting\nhello = Hello \\u00e9\nlong=one \\\n    two\nkey\\:x: v\n"))
    assert [(u.key, u.source) for u in props.units] == [("hello", "Hello é"), ("long", "one two"), ("key:x", "v")]
    formats.apply(props, {"hello": "Ciao è", "long": "uno due"}, False)
    out = formats.write(props, tmp_path, "messages", "it")[0].read_text(encoding="utf-8")
    assert "# greeting\nhello=Ciao \\u00e8\nlong=uno due\n" == out                 # the source used \u escapes


def test_monolingual_target_file_merged(tmp_path):
    source = _write(tmp_path, "en.json", json.dumps({"a": "Yes", "b": "No"}))
    target = _write(tmp_path, "it.json", json.dumps({"a": "Sì"}))
    catalogue = formats.read(source, target_path=target)
    assert [(u.key, u.target) for u in catalogue.units] == [("a", "Sì"), ("b", None)]


# --------------------------------------------------------------------------- #
# Documents and subtitles
# --------------------------------------------------------------------------- #

def test_docx_layout_kept(tmp_path):
    docx = pytest.importorskip("docx")
    document = docx.Document()
    document.sections[0].header.paragraphs[0].text = "Header text"
    paragraph = document.add_paragraph("Hello ")
    paragraph.add_run("bold world").bold = True
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "Cell one"
    table.cell(0, 1).text = "Cell two"
    document.add_paragraph("")
    path = tmp_path / "doc.docx"
    document.save(path)
    catalogue = formats.read(path)
    texts = {u.source: u.key for u in catalogue.units}
    assert set(texts) == {"Hello bold world", "Cell one", "Cell two", "Header text"}
    formats.apply(catalogue, {texts["Hello bold world"]: "Ciao mondo in grassetto", texts["Cell one"]: "Cella uno",
                              texts["Header text"]: "Intestazione"}, draft=True)
    output = formats.write(catalogue, tmp_path / "out", "doc", "it")[0]
    assert output.name == "doc_it_DRAFT.docx"
    again = docx.Document(output)
    assert again.paragraphs[0].text == "Ciao mondo in grassetto"
    assert again.paragraphs[0].runs[1].bold                                     # the main (longest) run kept its style
    assert again.tables[0].cell(0, 0).text == "Cella uno" and again.tables[0].cell(0, 1).text == "Cell two"
    assert again.sections[0].header.paragraphs[0].text == "Intestazione"
    with zipfile.ZipFile(path) as a, zipfile.ZipFile(output) as b:
        assert a.namelist() == b.namelist()
        original = a.read("word/document.xml").decode()
        if "mc:Ignorable" in original:
            assert "mc:Ignorable" in b.read("word/document.xml").decode()


def test_xlsx_and_pptx(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    book = openpyxl.Workbook()
    sheet = book.active
    sheet["A1"], sheet["B1"], sheet["A2"] = "Price", 12.5, "Total"
    path = tmp_path / "prices.xlsx"
    book.save(path)
    catalogue = formats.read(path)
    assert sorted(u.source for u in catalogue.units) == ["Price", "Total"]
    formats.apply(catalogue, {u.key: {"Price": "Prezzo", "Total": "Totale"}[u.source] for u in catalogue.units}, False)
    again = openpyxl.load_workbook(formats.write(catalogue, tmp_path, "prices", "it")[0]).active
    assert (again["A1"].value, again["B1"].value, again["A2"].value) == ("Prezzo", 12.5, "Totale")
    pptx = pytest.importorskip("pptx")
    deck = pptx.Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[1])
    slide.shapes.title.text = "Quarterly results"
    slide.placeholders[1].text = "Revenue grew"
    deck.save(tmp_path / "deck.pptx")
    catalogue = formats.read(tmp_path / "deck.pptx")
    formats.apply(catalogue, {u.key: u.source.upper() for u in catalogue.units}, False)
    shown = pptx.Presentation(formats.write(catalogue, tmp_path, "deck", "it")[0]).slides[0]
    assert shown.shapes.title.text == "QUARTERLY RESULTS" and shown.placeholders[1].text == "REVENUE GREW"


def _odt(path: Path) -> Path:
    content = ('<?xml version="1.0" encoding="UTF-8"?><office:document-content '
               'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
               'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
               'xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0" office:version="1.3">'
               '<office:body><office:text><text:h text:outline-level="1">Title</text:h>'
               '<text:p text:style-name="P1">Hello<text:s/><text:span text:style-name="B">bold</text:span> end'
               '<draw:frame draw:name="f"/></text:p></office:text></office:body></office:document-content>')
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(zipfile.ZipInfo("mimetype"), "application/vnd.oasis.opendocument.text")
        archive.writestr("content.xml", content, compress_type=zipfile.ZIP_DEFLATED)
        archive.writestr("META-INF/manifest.xml", "<manifest/>", compress_type=zipfile.ZIP_DEFLATED)
    return path


def test_odt_text_replaced_frames_and_mimetype_kept(tmp_path):
    catalogue = formats.read(_odt(tmp_path / "a.odt"))
    assert [(u.key, u.source) for u in catalogue.units] == [("content.xml#1", "Title"),
                                                            ("content.xml#2", "Hello bold end")]
    formats.apply(catalogue, {"content.xml#1": "Titolo", "content.xml#2": "Ciao grassetto fine"}, False)
    output = formats.write(catalogue, tmp_path, "a", "it")[0]
    with zipfile.ZipFile(output) as archive:
        first = archive.infolist()[0]
        assert first.filename == "mimetype" and first.compress_type == zipfile.ZIP_STORED
        content = archive.read("content.xml").decode()
    assert "draw:frame" in content and 'text:style-name="P1"' in content
    assert [u.source for u in formats.read(output).units] == ["Titolo", "Ciao grassetto fine"]


def test_subtitles_timing_kept(tmp_path):
    srt = "1\n00:00:01,000 --> 00:00:02,500\nHello <i>there</i>\n\n2\n00:00:03,000 --> 00:00:04,000\nBye\n"
    catalogue = formats.read(_write(tmp_path, "film.srt", srt))
    formats.apply(catalogue, {"1": "Ciao <i>a te</i>"}, draft=True)
    text = formats.write(catalogue, tmp_path, "film", "it")[0].read_text(encoding="utf-8")
    assert text.startswith("1\n00:00:01,000 --> 00:00:02,500\nCiao <i>a te</i>\n") and "Bye" in text


# --------------------------------------------------------------------------- #
# Translation memory
# --------------------------------------------------------------------------- #

def test_match_scores():
    assert memory.match_score("Save the file.", "Save the file.") == 100
    assert memory.match_score("Save the file.", "save  the file") == 99
    # 7 tokens (The cat sat on the mat .), one substituted: floor(100 * 6/7) = 85
    assert memory.match_score("The cat sat on the mat.", "The cat sat on the hat.") == 85
    # 3 tokens vs 5: two inserted -> floor(100 * (1 - 2/5)) = 60
    assert memory.match_score("Open the file", "Open the new file now") == 60
    assert memory.match_score("abc", "xyz") == 0


def test_memory_tmx_lookup_pretranslate(tmp_path):
    tm = memory.TranslationMemory.named(tmp_path, "client")
    tmx = memory.write_tmx([("The cat sat on the mat.", "Il gatto era sul tappeto.", "x"),
                            ("Save the file.", "Salva il file.", "")], "en", "it")
    report = memory.import_tmx(tm, tmx, "old.tmx")
    assert report == {"pairs": 2, "added": 2, "languages": ["en->it"]}
    assert memory.import_tmx(tm, tmx, "old.tmx")["added"] == 0                  # stored once
    found = tm.lookup("The cat sat on the hat.", "en-GB", "it-IT", 70)
    assert [(m.score, m.target) for m in found] == [(85, "Il gatto era sul tappeto.")]
    assert tm.lookup("Something else entirely here", "en", "it", 70) == []
    po = formats.read(_write(tmp_path, "a.po", 'msgid "Save the file."\nmsgstr ""\n\nmsgid "The cat sat on the '
                                               'hat."\nmsgstr ""\n\nmsgid "Nothing"\nmsgstr ""\n'))
    result = memory.pretranslate(po, tm, "en", "it", 75)
    assert result["filled"] == 2 and result["bands"]["100"] == 1 and result["bands"]["85-94"] == 1
    assert [(u.target, u.draft) for u in po.units] == [("Salva il file.", False),
                                                       ("Il gatto era sul tappeto.", True), (None, False)]
    with pytest.raises(TranslationFormatError):
        memory.TranslationMemory.named(tmp_path, "../escape")


def test_memory_never_stores_drafts(tmp_path):
    tm = memory.TranslationMemory(tmp_path / "m.sqlite")
    catalogue = formats.read(_write(tmp_path, "a.po", PO))
    report = tm.add_catalogue(catalogue, "en", "it", "a.po")
    assert report == {"pairs": 1, "added": 1, "drafts_skipped": 1}               # "Apri" is fuzzy
    assert [p[:2] for p in tm.all_pairs("en", "it")] == [("Save", "Salva")]


def test_alignment_gale_church():
    source = ["The weather is nice today.", "We go to the beach.",
              "Afterwards we eat ice cream and we walk along the long sandy shore until the sunset."]
    target = ["Oggi il tempo è bello.", "Andiamo al mare.", "Poi mangiamo il gelato.",
              "E camminiamo lungo la lunga spiaggia sabbiosa fino al tramonto."]
    pairs = memory.align(source, target)
    assert pairs[0] == (source[0], target[0]) and pairs[1] == (source[1], target[1])
    assert pairs[2] == (source[2], target[2] + " " + target[3])                   # a 1-2 bead
    text_pairs = memory.align_texts("One. Two.\n\nThree.", "Uno. Due.\n\nTre.")
    assert text_pairs == [("One.", "Uno."), ("Two.", "Due."), ("Three.", "Tre.")]


# --------------------------------------------------------------------------- #
# Term bases
# --------------------------------------------------------------------------- #

TBX = '''<?xml version="1.0"?><martif type="TBX-Basic" xml:lang="en"><text><body>
<termEntry id="1"><descrip type="definition">a computer that serves</descrip>
 <langSet xml:lang="en"><tig><term>server</term></tig></langSet>
 <langSet xml:lang="it"><tig><term>server</term></tig>
  <tig><term>servente</term><termNote type="administrativeStatus">deprecatedTerm-admn-sts</termNote></tig></langSet>
</termEntry>
<termEntry id="2"><langSet xml:lang="en-US"><ntig><termGrp><term>printer</term></termGrp></ntig></langSet>
 <langSet xml:lang="it-IT"><ntig><termGrp><term>stampante</term></termGrp></ntig></langSet></termEntry>
</body></text></martif>'''


def test_termbase_tbx_csv_lookup_export(tmp_path):
    base = terms.TermBase.named(tmp_path, "it")
    rows = terms.read_tbx(TBX.encode(), "en", "it")
    assert rows == [("server", "server", "preferred", "a computer that serves"),
                    ("server", "servente", "forbidden", "a computer that serves"),
                    ("printer", "stampante", "preferred", "")]
    assert base.add(rows, "en", "it", "client.tbx") == 3
    base.add(terms.read_csv_glossary("en;it;note\nfile;file;\nfolder;cartella;UI\n", "en", "it"), "en", "it", "g.csv")
    found = base.find_terms("Two printers and the servers' folders", "en", "it")
    assert {f["source"]: (f["approved"], f["forbidden"]) for f in found} == {
        "printer": (["stampante"], []), "server": (["server"], ["servente"]), "folder": (["cartella"], [])}
    assert terms.contains("le due stampanti", "stampante")                       # inflected through the stem
    exported = terms.write_tbx(base.entries("en", "it"), "en", "it")
    note = "a computer that serves"
    assert sorted(terms.read_tbx(exported, "en", "it")) == [
        ("file", "file", "preferred", ""), ("folder", "cartella", "preferred", "UI"),
        ("printer", "stampante", "preferred", ""), ("server", "servente", "forbidden", note),
        ("server", "server", "preferred", note)]
    assert terms.write_csv(base.entries("en", "it"), "en", "it").decode().splitlines()[:2] == [
        "en,it,status,note", "file,file,preferred,"]


# --------------------------------------------------------------------------- #
# QA
# --------------------------------------------------------------------------- #

def _unit(source, target, **kw):
    from engine.domains.humanities.translation.units import Unit
    return Unit("k", source, target, **kw)


def _checks(source, target, src="en", tgt="it", **kw):
    return {f["check"] for f in qa.check_unit(_unit(source, target), src, tgt, **kw)}


def test_qa_numbers_and_separators():
    assert _checks("Pay 1,234.50 EUR by 12/03/2026.", "Paga 1.234,50 EUR entro il 12/03/2026.") == set()
    finding = qa.check_unit(_unit("Take 10 tablets.", "Prendi 100 compresse."), "en", "it")
    assert [f["message"] for f in finding if f["check"] == "numbers"] == [
        "numbers differ (missing in the target: 10; not in the source: 100)"]
    assert "numbers" not in _checks("Version 2.5", "Versione 2.5")              # the source convention is accepted
    assert "numbers" in _checks("Version 2.5", "Versione 2,6")


def test_qa_other_checks(tmp_path):
    assert _checks("Save", "") == {"untranslated"}
    assert "placeholders" in _checks("Hello %s!", "Ciao!")
    assert "same_as_source" in _checks("Open the file", "Open the file")
    assert "spaces" in _checks("Open the file", "Apri  il file")
    assert "punctuation" in _checks("Done.", "Fatto")
    assert "punctuation" in _checks("Are you sure?", "Sei sicuro ?")
    assert "punctuation" in _checks("Are you sure?", "Êtes-vous sûr?", tgt="fr")
    assert "punctuation" not in _checks("Are you sure?", "Êtes-vous sûr\u202f?", tgt="fr")
    assert "punctuation" in _checks("Are you sure?", "Estás seguro?", tgt="es")
    assert "repeated_word" in _checks("Open the file", "Apri il il file")
    assert "length" in {f["check"] for f in qa.check_unit(_unit("Save", "Salvataggio", max_length=6), "en", "it")}
    base = terms.TermBase(tmp_path / "t.sqlite")
    base.add([("printer", "stampante", "preferred", ""), ("printer", "printer", "forbidden", "")], "en", "it", "x")
    findings = qa.check_unit(_unit("The printer is off.", "La printer è spenta."), "en", "it", termbase=base)
    assert [f["message"] for f in findings if f["check"] == "terminology"] == [
        "'printer' should be translated as 'stampante'", "forbidden term 'printer' used for 'printer'"]


def test_qa_catalogue_consistency_and_drafts(tmp_path):
    catalogue = formats.read(_write(tmp_path, "a.po", 'msgid "Close"\nmsgstr "Chiudi"\n\nmsgctxt "x"\nmsgid "Close"'
                                                     '\nmsgstr "Esci"\n\n#, fuzzy\nmsgid "Quit"\nmsgstr "Esci"\n'))
    report = qa.check_catalogue(catalogue, "en", "it")
    assert report["drafts_to_review"] == 1 and report["counts"]["consistency"] == 2
    assert {"source": "Close", "targets": ["Chiudi", "Esci"], "level": "warning", "check": "consistency"} in \
        report["consistency"]


def test_back_check_flags_low_scores():
    report = qa.back_check([("1", "Turn off the oven after 20 minutes.", "Turn off the oven after 20 minutes."),
                            ("2", "Keep away from children.", "Keep the children close."),
                            ("3", "Use 5 ml.", "Use 50 ml.")], "en", threshold=60)
    flags = {row["key"]: row["flag"] for row in report["rows"]}
    assert flags == {"1": False, "2": True, "3": True} and report["flagged"] == 2
    assert report["rows"][-1]["score"] == 100


def test_carlegid_catalogues(tmp_path):
    (tmp_path / "keys.json").write_text(json.dumps(["Open {name}", "Save", "Settings and preferences", "Quit"]))
    (tmp_path / "it.json").write_text(json.dumps({"Open {name}": "Apri {nome}", "Save": "Salva",
                                                  "Settings and preferences": "Settings and preferences",
                                                  "Old": "Vecchio"}, ensure_ascii=False))
    report = qa.carlegid_report(tmp_path)["languages"]["it"]
    assert (report["missing"], report["extra"], report["identical_to_english"], report["placeholder_problems"]) == \
        (1, 1, 1, 1)
    catalogue = qa.carlegid_catalogue(tmp_path, "it")
    formats.apply(catalogue, {"Quit": "Esci", "Open {name}": "Apri {name}"}, draft=True)
    output = formats.write(catalogue, tmp_path / "out", "carlegid", "it")[0]
    text = output.read_text(encoding="utf-8")
    assert "\n" not in text and json.loads(text) == {"Open {name}": "Apri {name}", "Save": "Salva",
                                                     "Settings and preferences": "Settings and preferences",
                                                     "Quit": "Esci"}
    assert output.name == "carlegid_it_DRAFT.json"


def test_real_carlegid_catalogues_are_readable():
    from engine.core.settings import PROJECT_ROOT

    report = qa.carlegid_report(PROJECT_ROOT / "interface" / "i18n", ["it"])
    assert report["strings"] > 100 and "it" in report["languages"]


# --------------------------------------------------------------------------- #
# Machine translation wrapper (engines mocked: nothing installed, nothing downloaded)
# --------------------------------------------------------------------------- #

def test_mt_protects_placeholders_and_reports_lost(monkeypatch):
    from engine.domains.humanities.translation import mt

    seen = []

    def fake(texts, source, target):
        seen.extend(texts)
        return [t.replace("Hello", "Ciao").replace("⟦2⟧", "") for t in texts]

    monkeypatch.setattr(mt, "_argos", fake)
    drafts = mt.translate(["Hello %s <b>x</b>", ""], "en", "it", "argos")
    assert seen == ["Hello ⟦1⟧ ⟦2⟧x⟦3⟧"]                                           # the engine never sees them
    assert drafts[0].text == "Ciao %s x</b>" and drafts[0].lost == ["<b>"] and drafts[1].text == ""


def test_mt_choose_reports_what_is_missing(monkeypatch, tmp_path):
    from engine.domains.humanities.translation import mt

    monkeypatch.setattr(mt, "_module", lambda name: False)
    with pytest.raises(mt.MachineTranslationUnavailable, match="Argos Translate is not installed; OPUS-MT needs"):
        mt.choose("en", "it")
    monkeypatch.setattr(mt, "_module", lambda name: name in ("ctranslate2", "sentencepiece"))
    folder = tmp_path / "en-it"
    folder.mkdir()
    (folder / "model.bin").write_bytes(b"x")
    (folder / "source.spm").write_bytes(b"x")
    assert mt.choose("en-US", "it", "auto", str(tmp_path)) == "opus_mt"
    assert mt.engines_status(str(tmp_path))["opus_mt"]["directions"] == ["en-it"]
