"""
Regression tests of the humanities defects fixed in the review of 2026-10-29: segmented XLIFF 1.2 written back, PSPP
CSV dialect, a POT compiled to a loadable MO, PCA data written with decimal points, World Bank pages, projected raster
points, a legal 0 threshold, new flashcards not counted as due, news_compare and a filtered digest, Italian course
labels, plural lists in category formats, the quiz page's numeric sort, AUDIT cells coded as indices.
"""

from __future__ import annotations

import asyncio
import gettext as stdlib_gettext
import io
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.domains.humanities.translation import formats


def _write(folder: Path, name: str, text: str) -> Path:
    path = folder / name
    path.write_text(text, encoding="utf-8")
    return path


SEGMENTED = '''<xliff version="1.2" xmlns="urn:oasis:names:tc:xliff:document:1.2"><file source-language="en"
 target-language="it" datatype="plaintext" original="a"><body>
 <trans-unit id="a1"><source>One. Two.</source><seg-source><mrk mtype="seg" mid="1">One.</mrk> <mrk mtype="seg"
 mid="2">Two.</mrk></seg-source></trans-unit></body></file></xliff>'''


def test_segmented_xliff12_targets_are_written(tmp_path):
    catalogue = formats.read(_write(tmp_path, "job.xlf", SEGMENTED))
    assert [u.key for u in catalogue.units] == ["a1/1", "a1/2"]
    assert formats.apply(catalogue, {"a1/1": "Uno.", "a1/2": "Due."}, draft=False)["applied"] == 2
    output = formats.write(catalogue, tmp_path / "out", "job", "it")[0]
    again = formats.read(output)
    assert [(u.key, u.target) for u in again.units] == [("a1/1", "Uno."), ("a1/2", "Due.")]
    assert 'state="translated"' in output.read_text(encoding="utf-8")
    partial = formats.read(_write(tmp_path, "part.xlf", SEGMENTED))
    formats.apply(partial, {"a1/2": "Due."}, draft=False)
    text = formats.write(partial, tmp_path / "out", "part", "it")[0].read_text(encoding="utf-8")
    assert "Due." in text and 'state="needs-translation"' in text


def test_pspp_csv_one_sniffed_delimiter_and_decimal_comma(tmp_path):
    from engine.domains.humanities.social_science import spss

    data = _write(tmp_path, "d.csv", "a;b\n3,5;x\n4,25;y\n")
    lines = "\n".join(spss.data_lines(str(data), [("a", "F8.2"), ("b", "A1")]))
    assert '/DELIMITERS=";"' in lines and lines.startswith("SET DECIMAL=COMMA.")
    plain = _write(tmp_path, "p.csv", "a,b\n3.5,x\n4,y\n")
    lines = "\n".join(spss.data_lines(str(plain), [("a", "F8.1"), ("b", "A1")]))
    assert '/DELIMITERS=","' in lines and "DECIMAL" not in lines


POT = '''msgid ""
msgstr ""
"Content-Type: text/plain; charset=CHARSET\\n"
"Language: \\n"
"Plural-Forms: nplurals=INTEGER; plural=EXPRESSION;\\n"

msgid "Save"
msgstr ""

msgid "One file"
msgid_plural "%d files"
msgstr[0] ""
msgstr[1] ""
'''


@pytest.mark.parametrize("language, forms", [("it", "nplurals=2; plural=(n != 1);"), ("xx", "")])
def test_pot_header_placeholders_replaced_and_mo_loads(tmp_path, language, forms):
    catalogue = formats.read(_write(tmp_path, "app.pot", POT))
    formats.apply(catalogue, {"Save": "Salva", "One file": ["Un file", "%d file"]}, draft=False)
    po, mo = formats.write(catalogue, tmp_path / "out", "app", language, compile_mo=True)
    text = po.read_text(encoding="utf-8")
    assert "CHARSET" not in text and "INTEGER" not in text and "charset=UTF-8" in text
    assert (f"Plural-Forms: {forms}" in text) if forms else ("Plural-Forms" not in text)
    loaded = stdlib_gettext.GNUTranslations(io.BytesIO(mo.read_bytes()))
    assert loaded.gettext("Save") == "Salva" and loaded.ngettext("One file", "%d files", 3) == "%d file"


def test_pca_table_for_r_has_decimal_points(services, tmp_path, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.humanities.social_science import data, rengine
    from engine.domains.humanities.social_science.tools import SocialFactorAnalysisTool
    from tests.unit.domains.humanities.social_science.test_socialscience_agent import _context

    monkeypatch.setattr(dependencies, "require", lambda agent, keys, settings=None: "")
    seen = {}

    async def fake_run_fixed(context, script, parameters, folder, stem, readable, label):
        seen["table"] = Path(parameters["data"]).read_text(encoding="utf-8")
        return {"eig": [], "variables": {}}, folder / f"{stem}.R"

    monkeypatch.setattr(rengine, "run_fixed", fake_run_fixed)
    context, _events = _context(services)
    dataset = data.Dataset({"a": ["3,5", "4,25", "1"], "b": ["2", "7,5", "x"]})
    asyncio.run(SocialFactorAnalysisTool()._factominer(context, dataset, tmp_path / "s.csv", "pca", ["a", "b"], [],
                                                       2, {}))
    assert seen["table"].splitlines() == ["a;b", "3.5;2.0", "4.25;7.5", "1.0;x"]


def test_world_bank_pages_fetched_and_truncation_said():
    from engine.domains.humanities.geography import places

    def page(n, pages):
        return [{"page": n, "pages": pages, "total": pages * 2},
                [{"country": {"value": "Italy"}, "countryiso3code": "ITA", "date": str(2000 + 2 * n + k),
                  "value": n, "indicator": {"value": "Population"}} for k in (0, 1)]]

    urls = []

    async def fetch(url):
        urls.append(url)
        return page(int(url.rsplit("page=", 1)[1]) if "&page=" in url else 1, 3)

    merged = asyncio.run(places.fetch_world_bank("https://x/indicator/SP?format=json", fetch, max_pages=2))
    result = places.parse_world_bank(merged)
    assert len(result["rows"]) == 4 and urls[-1].endswith("&page=2")
    assert "only 2 of 3 pages" in result["truncated"]
    complete = places.parse_world_bank(asyncio.run(places.fetch_world_bank("https://x/i?f=json", fetch, 5)))
    assert len(complete["rows"]) == 6 and "truncated" not in complete


def test_projected_raster_points_by_x_y():
    from engine.domains.humanities.geography.tools.raster import _raster_xy

    projected = SimpleNamespace(geographic=False)
    assert _raster_xy(projected, {"x": 650000, "y": 4800000}) == (650000.0, 4800000.0)
    assert _raster_xy(SimpleNamespace(geographic=True), {"lat": 43.8, "lon": 10.5}) == (10.5, 43.8)


def test_describe_groups_threshold_zero_kept():
    from engine.domains.humanities.social_science.tools.describe_groups import _threshold

    assert _threshold(0) == 0.0 and _threshold(None) == 2.0 and _threshold("") == 2.0 and _threshold(3) == 3.0


def test_learner_progress_counts_new_cards_apart():
    from engine.domains.humanities.teacher.tools.learner import TeachLearnerTool

    deck = {"name": "d", "cards": [{"state": None}, {"state": {"reviews": 2, "due": "2000-01-01",
                                                               "last_review": "1999-12-01", "stability": 5}},
                                   {"state": {"reviews": 1, "due": "2999-01-01", "last_review": date.today()
                                              .isoformat(), "stability": 5}}]}
    store = SimpleNamespace(names=lambda kind: ["d"] if kind == "decks" else [],
                            read=lambda kind, name, default=None: deck)
    progress = TeachLearnerTool.progress(store, {"name": "L", "log": []})
    assert progress["decks"][0]["due_today"] == 1 and progress["decks"][0]["new"] == 1


def test_news_compare_query_searches_what_the_digest_filtered_out():
    from engine.domains.humanities.society import fetch

    fetch.remember("chat-review", ["kept"], [], ["kept", "filtered"])
    assert fetch.recalled("chat-review") == (["kept"], [])
    assert fetch.recalled("chat-review", everything=True) == (["kept", "filtered"], [])


def test_italian_course_labels():
    from engine.domains.humanities.teacher import courses

    lessons = [{"title": "A", "objectives": ["spiegare A"]}, {"title": "B", "objectives": ["applicare B"]}]
    course = courses.build("Corso", "obiettivo", lessons, start="2026-10-12", language="it")
    titles = [lesson["title"] for lesson in courses.lessons(course)]
    assert "Verifica: Modulo 1" in titles and "Progetto finale" in titles
    assert "Checkpoint: Module 1" in [lesson["title"] for lesson in courses.lessons(
        courses.build("C", "g", lessons, start="2026-10-12"))]


def test_plural_list_in_a_category_format(tmp_path):
    android = ('<resources><plurals name="files"><item quantity="one">%d file</item>'
               '<item quantity="other">%d files</item></plurals></resources>')
    catalogue = formats.read(_write(tmp_path, "strings.xml", android))
    assert formats.apply(catalogue, {"files": ["%d file", "%d file"]}, draft=False)["applied"] == 1
    text = formats.write(catalogue, tmp_path / "out", "strings", "it")[0].read_text(encoding="utf-8")
    assert 'quantity="one"' in text and 'quantity="0"' not in text
    report = formats.apply(catalogue, {"files": ["a", "b", "c"]}, draft=False)
    assert report["applied"] == 0 and "by category" in report["placeholder_problems"]["files"][0]


def test_quiz_page_sorts_answers_as_numbers():
    from engine.domains.humanities.teacher import pages

    page = pages.quiz_page("Q", [{"id": "1", "kind": "multi", "question": "?", "options": list("abcdefghijkl"),
                                  "answer": [2, 10]}])
    assert ".sort((a,b)=>a-b)" in page and ".sort().join" not in page


def test_audit_cells_coded_as_indices():
    from engine.domains.humanities.psychology import scales

    row = {f"a{i}": "0" for i in range(1, 11)} | {"a9": "2", "a10": "1"}
    columns = [f"a{i}" for i in range(1, 11)]
    assert scales.from_table("audit", row, columns, "index")[-2:] == [2, 1]
    assert scales.from_table("audit", {**row, "a10": "4"}, columns, "points")[-2:] == [1, 2]
    with pytest.raises(ValueError):
        scales.from_table("audit", row, columns, "points")              # "1" is not a point value of item 10
    with pytest.raises(ValueError):
        scales.from_table("audit", row, columns, "codes")
