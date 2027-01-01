"""
History computations (engine/domains/humanities/history), with small fixtures and expected values known independently of the code:

  - calendars: JDN of reference days (2000-01-01 = 2451545, the Gregorian reform 1582-10-04 Julian = 2299160 and
    1582-10-15 Gregorian = 2299161, JDN 0 = 1 January 4713 BC Julian), the October Revolution (25 October 1917
    Julian = 7 November Gregorian), weekdays, BC years without a year 0, invalid days refused, the reform per
    state, other calendars through convertdate (a fake module: JD = JDN - 0.5) or "needs convertdate";
  - timelines: dates from Ga to days, TimelineJS JSON / CSV round trips, unverified events, PNG / HTML drawing,
    the logarithmic axis for deep time;
  - past values: lire / euro fixed rate, ISTAT matrices from CSV and xlsx (with ISTAT's own notes), the download hint;
  - historical maps: snapshot choice, polity at a place (holes respected), bbox / names filters, labels;
  - genealogy: GEDCOM write -> read round trip (CONC / CONT), structural errors and implausible dates, Gramps XML
    (gzip), dangerous XML refused, the charts;
  - old documents: ALTO and PAGE XML text; offline Wikipedia not set up / with a fake archive; source parsers.
"""

from __future__ import annotations

import asyncio
import gzip
import json
import sys
import types

import pytest

# --------------------------------------------------------------------------- #
# Calendars
# --------------------------------------------------------------------------- #


def test_reference_days_and_round_trips():
    from engine.domains.humanities.history import calendars as c

    assert c.gregorian_to_jdn(2000, 1, 1) == 2451545
    assert c.julian_to_jdn(1582, 10, 4) == 2299160 and c.gregorian_to_jdn(1582, 10, 15) == 2299161
    assert c.julian_to_jdn(-4712, 1, 1) == 0                       # 1 January 4713 BC (Julian)
    assert c.jdn_to_gregorian(c.julian_to_jdn(1917, 10, 25)) == (1917, 11, 7)
    assert c.Day(2299161).weekday == "Friday" and c.Day(2451545).weekday == "Saturday"
    for jdn in range(0, 2_600_000, 7919):
        assert c.gregorian_to_jdn(*c.jdn_to_gregorian(jdn)) == jdn
        assert c.julian_to_jdn(*c.jdn_to_julian(jdn)) == jdn


def test_parsing_bc_and_invalid_days():
    from engine.domains.humanities.history import calendars as c

    assert c.parse_ymd("44-03-15 BC") == (-43, 3, 15) == c.parse_ymd("15/03/44 a.C.")
    assert c.parse_ymd({"year": 44, "month": 3, "day": 15, "era": "BC"}) == (-43, 3, 15)
    result = c.convert("44-03-15 BC", "julian")
    assert result["results"]["julian"] == "15 March 44 BC" and result["jdn"] == 1705426
    with pytest.raises(c.CalendarError, match="no year 0"):
        c.parse_ymd("0-01-01 BC")
    with pytest.raises(c.CalendarError, match="does not exist"):
        c.convert("1900-02-29", "gregorian")                     # 1900 is not a Gregorian leap year
    assert c.convert("1900-02-29", "julian")["results"]["gregorian"] == "1900-03-13"
    # a Julian Date before the epoch rounds down to a negative day (refused), not up to JDN 0
    assert c.to_jdn("2451544.5", "jd") == 2451545 and c.to_jdn("-0.5", "jd") == 0
    with pytest.raises(c.CalendarError, match="4713 BC"):
        c.convert("-1.2", "jd")


def test_reform_per_state_and_proleptic_note():
    from engine.domains.humanities.history import calendars as c

    london = c.convert("1752-09-02", "julian", None, "Inghilterra")
    assert london["results"]["gregorian"] == "1752-09-13" and london["in_force"] == "julian"
    assert c.calendar_in_force(c.gregorian_to_jdn(1752, 9, 14), "great_britain") == "gregorian"
    rome = c.convert("1582-10-04", "julian", ["gregorian"], "italia")
    assert any("PROLEPTIC" in note for note in rome["notes"])
    unknown = c.convert("1700-01-01", "gregorian", None, "Atlantis")
    assert unknown["in_force"] == "" and "not in CarlEgid's table" in unknown["notes"][0]


def test_other_calendars_need_convertdate_or_use_it(monkeypatch):
    from engine.domains.humanities.history import calendars as c

    monkeypatch.setitem(sys.modules, "convertdate", None)
    result = c.convert("2000-01-01", "gregorian", ["hebrew", "jdn"])
    assert result["results"] == {"jdn": "2451545"} and "needs the convertdate library" in result["unavailable"]["hebrew"]

    seen = []
    hebrew = types.SimpleNamespace(from_jd=lambda jd: (seen.append(jd), (5760, 10, 23))[1],
                                   to_jd=lambda y, m, d: 2451544.5)
    package = types.ModuleType("convertdate")
    package.hebrew = hebrew
    monkeypatch.setitem(sys.modules, "convertdate", package)
    monkeypatch.setitem(sys.modules, "convertdate.hebrew", hebrew)
    result = c.convert("2000-01-01", "gregorian", ["hebrew"])
    assert result["results"]["hebrew"] == "5760-10-23" and seen == [2451544.5]   # midnight JD = JDN - 0.5
    assert c.convert("5760 10 23", "ebraico", ["gregorian"])["results"]["gregorian"] == "2000-01-01"


# --------------------------------------------------------------------------- #
# Timelines
# --------------------------------------------------------------------------- #

def test_timeline_dates():
    from engine.domains.humanities.history.timeline import TimelineError, display, parse_point

    assert parse_point("4.54 Ga").year == pytest.approx(1950 - 4.54e9)
    assert parse_point("4,54 Ga").year == pytest.approx(1950 - 4.54e9)
    assert parse_point("66 Ma").deep and display(parse_point("66 Ma")) == "66 million years ago"
    assert parse_point("44 BC").whole_year == -43 and display(parse_point("44 BC")) == "44 BC"
    assert parse_point("10000 BP").year == -8050
    # thousands separators are not decimal commas: "10,000 BP" is ten thousand years, not ten
    assert parse_point("10,000 BP").year == -8050 and parse_point("1,234,567 years ago").year == 1950 - 1234567
    assert parse_point("2,5 Ma").year == pytest.approx(1950 - 2.5e6)
    point = parse_point("c. 1450")
    assert point.approximate and display(point) == "c. 1450"
    assert display(parse_point("1492-10-12")) == "1492-10-12"
    for bad in ("yesterday", "0 BC", "1492-13-01", ""):
        with pytest.raises(TimelineError):
            parse_point(bad)


def _sample():
    from engine.domains.humanities.history.timeline import from_spec

    return from_spec({"title": "Italia & <Roma>", "events": [
        {"title": "Founding of Rome", "start": "753 BC", "group": "Rome", "source": "Livy, Ab Urbe Condita I"},
        {"title": "Western Empire", "start": "27 BC", "end": "476", "group": "Rome", "source": "https://example.org/r"},
        {"title": "Unification", "start": "1861-03-17", "group": "Italy"},
        {"title": "Broken", "start": "sometime"},
        {"title": "Backwards", "start": "1900", "end": "1800"}]})


def test_timeline_build_round_trips_and_unverified():
    from engine.domains.humanities.history import timeline as tl

    data = _sample()
    assert [e.title for e in data.events] == ["Founding of Rome", "Western Empire", "Unification"]
    assert len(data.errors) == 2 and [e.title for e in data.unverified] == ["Unification"]
    assert "UNVERIFIED (no source given): Unification" in tl.summary(data)
    tjs = tl.to_timelinejs(data)
    assert tjs["events"][0]["start_date"] == {"year": -752, "display_date": "753 BC"}
    assert tjs["events"][2]["start_date"]["month"] == 3 and tjs["title"]["text"]["headline"] == "Italia &amp; &lt;Roma&gt;"
    back = tl.from_spec(json.loads(json.dumps(tjs)))
    assert [(e.title, e.start.whole_year, e.group) for e in back.events] == \
        [(e.title, e.start.whole_year, e.group) for e in data.events] and back.title == "Italia & <Roma>"
    csv_back = tl.read_csv(tl.to_csv(data))
    assert [(e.title, e.start.whole_year, e.end.whole_year if e.end else None, e.source) for e in csv_back.events] == \
        [(e.title, e.start.whole_year, e.end.whole_year if e.end else None, e.source) for e in data.events]


def test_timeline_drawings(tmp_path):
    from PIL import Image

    from engine.domains.humanities.history import timeline as tl

    data = _sample()
    png = tl.render_png(data, tmp_path / "t.png")
    assert Image.open(png).size[0] == 1400
    page = tl.render_html(data)
    assert page.startswith("<!doctype html>") and "<script" not in page and "Italia &amp; &lt;Roma&gt;" in page
    assert "<em>unverified</em>" in page and 'href="https://example.org/r"' in page
    assert not tl.Axis(data, 0, 100).log
    deep = tl.from_spec([{"title": "Earth", "start": "4.54 Ga"}, {"title": "Today", "start": "2000"}])
    axis = tl.Axis(deep, 0, 100)
    assert axis.log and axis.x(deep.events[0].start.year) == pytest.approx(0) and \
        axis.x(2000) == pytest.approx(100) and "1 Ga" in [label for _, label in axis.ticks()]
    with pytest.raises(tl.TimelineError):
        tl.render_png(tl.Timeline(), tmp_path / "none.png")


# --------------------------------------------------------------------------- #
# Past values
# --------------------------------------------------------------------------- #

def test_lira_euro_and_index():
    from engine.domains.humanities.history import values

    assert values.lire_to_euro(1936.27) == pytest.approx(1.0) and values.euro_to_lire(10) == pytest.approx(19362.7)
    assert values.index_ratio(100, 50, 75) == pytest.approx(150)
    with pytest.raises(values.ValuesError):
        values.index_ratio(1, 0, 1)


def test_istat_tables_from_csv_and_xlsx(tmp_path):
    from openpyxl import Workbook

    from engine.domains.humanities.history import values

    folder = tmp_path / "istat"
    with pytest.raises(values.ValuesError, match="Download the current workbooks"):
        values.read_folder(folder)
    folder.mkdir()
    (folder / "Coeff_test.csv").write_text(
        "Coefficienti per tradurre valori monetari dei periodi sottoindicati in valori del periodo indicato\n"
        "Anni;2023;2024\n1960;30,5;31,25\n1961;29,75;30,5\n"
        "I valori anteriori al 2002 sono espressi in lire, da dividere per 1936,27\n", encoding="utf-8")
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["Coefficienti di prova", None, None])
    sheet.append([None, 2023, 2024, 2025])
    sheet.append([1970, 12.5, 12.75, 13.0])
    workbook.save(folder / "Coeff_test.xlsx")
    table = values.read_folder(folder)
    assert table.coefficients[(1960, 2024)] == 31.25 and table.coefficients[(1970, 2025)] == 13.0
    result = values.revalue(table, 1000, 1960, 2024)
    assert result["value"] == pytest.approx(31250) and result["coefficient"] == 31.25
    assert any("1936,27" in note for note in result["notes"])
    assert values.revalue(table, 1, 1970)["to_year"] == 2025                   # latest target year
    with pytest.raises(values.ValuesError, match="no ISTAT coefficient from 1950"):
        values.revalue(table, 1, 1950, 2024)


# --------------------------------------------------------------------------- #
# Historical maps
# --------------------------------------------------------------------------- #

def _square(x0, y0, x1, y1):
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]


def _snapshots(folder):
    world = folder / "geojson"
    world.mkdir(parents=True)
    empire = {"type": "Feature", "properties": {"NAME": "Roman Empire", "BORDERPRECISION": 1},
              "geometry": {"type": "Polygon", "coordinates": [_square(0, 30, 40, 50), _square(10, 35, 15, 40)]}}
    lake = {"type": "Feature", "properties": {"NAME": "Lake State", "SUBJECTO": "Roman Empire"},
            "geometry": {"type": "Polygon", "coordinates": [_square(10, 35, 15, 40)]}}
    other = {"type": "Feature", "properties": {"NAME": "Parthia"},
             "geometry": {"type": "MultiPolygon", "coordinates": [[_square(50, 30, 60, 40)]]}}
    (world / "world_bc200.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": [empire, lake,
                                                                                                     other]}))
    (world / "world_1500.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": [other]}))
    (world / "places.geojson").write_text("{}")


def test_basemaps_snapshots_and_queries(tmp_path):
    from engine.domains.humanities.history import basemaps

    with pytest.raises(basemaps.BasemapError, match="git clone --depth 1"):
        basemaps.choose(tmp_path / "missing", 100)
    _snapshots(tmp_path)
    assert [s.label for s in basemaps.snapshots(tmp_path)] == ["200 BC", "1500"]
    assert basemaps.choose(tmp_path, 1453).label == "200 BC" and basemaps.choose(tmp_path, 1600).label == "1500"
    assert basemaps.choose(tmp_path, -3000).label == "200 BC"                    # earlier than all: the first one
    data = basemaps.load(basemaps.choose(tmp_path, 0))
    assert [basemaps.describe_feature(f) for f in basemaps.at_place(data, 20, 45)] == \
        ["Roman Empire, border precision 1"]
    assert [f.properties["NAME"] for f in basemaps.at_place(data, 12, 37)] == ["Lake State"]   # inside the hole
    assert basemaps.at_place(data, 100, 0) == []
    assert [f.properties["NAME"] for f in basemaps.polities(data, (45, 25, 70, 45))] == ["Parthia"]
    assert [f.properties["NAME"] for f in basemaps.polities(data, names=["roman"])] == ["Roman Empire"]
    geo = basemaps.map_data(basemaps.polities(data), "200 BC")
    labels = [f for f in geo.features if f.kind == "Point"]
    assert labels[0].properties["name"] == "Roman Empire" and labels[0].coords[1] == pytest.approx(40, abs=1)


# --------------------------------------------------------------------------- #
# Genealogy
# --------------------------------------------------------------------------- #

TREE = {"people": [
    {"id": "I1", "name": "Giuseppe /Verdi/", "sex": "M", "birth": {"date": "1813-10-10", "place": "Le Roncole"},
     "death": "1901-01-27", "note": "first line\n" + "x" * 600},
    {"id": "I2", "name": "Carlo /Verdi/", "sex": "M", "birth": "1785", "death": "1867"},
    {"id": "I3", "name": "Luigia /Uttini/", "sex": "F", "birth": "1787", "death": "1851"}],
    "families": [{"id": "F1", "husband": "I2", "wife": "I3", "children": ["I1"], "marriage": "1805"}]}


def test_gedcom_write_read_round_trip():
    from engine.domains.humanities.history import gedcom

    text = gedcom.write_gedcom(TREE)
    assert text.startswith("0 HEAD\n") and text.endswith("0 TRLR\n") and "2 VERS 5.5.1" in text
    assert max(len(line) for line in text.splitlines()) <= gedcom.MAX_LINE and "2 CONC " in text
    tree = gedcom.read_gedcom(text.encode("utf-8"))
    verdi = tree.people["@I1@"]
    assert verdi.display == "Giuseppe Verdi" and verdi.events["birth"].date == "10 OCT 1813"
    assert verdi.events["birth"].place == "Le Roncole" and verdi.notes == ["first line\n" + "x" * 600]
    assert tree.parents("@I1@") == ["@I2@", "@I3@"] and tree.children("@I3@") == ["@I1@"]
    assert gedcom.validate(tree) == ([], [])
    assert tree.find("verdi") is verdi and tree.find("I2").display == "Carlo Verdi"
    with pytest.raises(gedcom.GedcomError, match="not among the people"):
        gedcom.write_gedcom({"people": [], "families": [{"id": "F1", "husband": "I9"}]})


def test_gedcom_structural_errors_and_implausible_dates():
    from engine.domains.humanities.history import gedcom

    broken = ("0 HEAD\n1 CHAR UTF-8\n0 @I1@ INDI\n1 NAME Anna /Rossi/\n1 SEX F\n1 BIRT\n3 DATE 1900\n"
              "1 FAMC @F9@\n0 @I2@ INDI\n1 NAME Bruno /Rossi/\n1 BIRT\n2 DATE ABT 1890\n1 DEAT\n2 DATE 1850\n"
              "1 FAMS @F1@\n0 @I3@ INDI\n1 NAME Carla /Rossi/\n1 BIRT\n2 DATE 1895\n1 FAMC @F1@\n"
              "0 @F1@ FAM\n1 HUSB @I2@\n1 CHIL @I3@\n1 CHIL @I7@\n0 @I1@ INDI\nnot a line\n")
    tree = gedcom.read_gedcom(broken.encode("latin-1"))
    errors, warnings = gedcom.validate(tree)
    text = "\n".join(errors)
    for expected in ("level jumps from 1 to 3", "duplicate identifier @I1@", "not a GEDCOM line",
                     "does not end with a TRLR", "FAMC @F9@ does not exist", "CHIL @I7@ does not exist"):
        assert expected in text
    joined = "\n".join(warnings)
    assert "Bruno Rossi: dies (1850) before being born (1890)" in joined
    assert "Bruno Rossi was 5 at the birth of Carla Rossi" in joined and "HEAD has no GEDC.VERS" in joined
    assert gedcom.date_year("BET 1800 AND 1810") == 1800 and gedcom.date_year("ABT 44 B.C.") == -44
    assert gedcom.date_year("@#DJULIAN@ 12 MAR 1700/01") == 1700 and gedcom.date_year("unknown") is None


GRAMPS = b"""<?xml version="1.0" encoding="UTF-8"?>
<database xmlns="http://gramps-project.org/xml/1.7.1/">
  <events>
    <event handle="_e1" id="E1"><type>Birth</type><dateval val="1813-10-10"/><place hlink="_p1"/></event>
    <event handle="_e2" id="E2"><type>Death</type><dateval val="1901-01-27" type="about"/></event>
  </events>
  <people>
    <person handle="_a" id="I1"><gender>M</gender><name type="Birth Name"><first>Giuseppe</first>
      <surname>Verdi</surname></name><eventref hlink="_e1"/><eventref hlink="_e2"/><childof hlink="_f"/></person>
    <person handle="_b" id="I2"><gender>M</gender><name><first>Carlo</first><surname>Verdi</surname></name>
      <parentin hlink="_f"/></person>
  </people>
  <families><family handle="_f" id="F1"><father hlink="_b"/><childref hlink="_a"/></family></families>
  <places><placeobj handle="_p1" id="P1"><pname value="Le Roncole"/></placeobj></places>
</database>"""


def test_gramps_xml_and_unsafe_xml(tmp_path):
    from engine.domains.humanities.history import gedcom

    path = tmp_path / "family.gramps"
    path.write_bytes(gzip.compress(GRAMPS))
    tree = gedcom.read_file(path)
    verdi = tree.people["_a"]
    assert tree.source_format == "Gramps XML" and verdi.display == "Giuseppe Verdi"
    assert verdi.events["birth"].date == "1813-10-10" and verdi.events["birth"].place == "Le Roncole"
    assert verdi.events["death"].date == "about 1901-01-27" and tree.parents("_a") == ["_b"]
    assert gedcom.validate(tree)[0] == []
    # Gramps ISO dates: the year is the first field (it was read as the day: "1813-10-10" -> 10)
    assert verdi.year("birth") == 1813 and verdi.year("death") == 1901 and verdi.life() == "1813-1901"
    assert gedcom.date_year("before 1850-03") == 1850 and gedcom.date_year("12 MAR 1850") == 1850
    assert gedcom.date_year("@#DHEBREW@ 5600") is None and gedcom.date_year("@#DJULIAN@ 1700") == 1700
    bomb =b'<?xml version="1.0"?><!DOCTYPE d [<!ENTITY a "aaaa">]><database>&a;</database>'
    with pytest.raises(gedcom.GedcomError, match="refused"):
        gedcom.read_gramps(bomb)


def test_family_charts(tmp_path):
    from PIL import Image

    from engine.domains.humanities.history import family_chart, gedcom

    tree = gedcom.read_gedcom(gedcom.write_gedcom(TREE).encode())
    ancestors = family_chart.ancestors_chart(tree, "@I1@", tmp_path / "a.png", 3)
    assert Image.open(ancestors).size[1] > 4 * family_chart.BOX_H
    descendants = family_chart.descendants_chart(tree, "@I2@", tmp_path / "d.png", 2)
    assert Image.open(descendants).size[0] >= family_chart.BOX_W


# --------------------------------------------------------------------------- #
# Old documents, offline Wikipedia, sources
# --------------------------------------------------------------------------- #

ALTO = b"""<?xml version="1.0"?><alto xmlns="http://www.loc.gov/standards/alto/ns-v4#"><Layout><Page><PrintSpace>
<TextBlock><TextLine><String CONTENT="Anno"/><SP/><String CONTENT="Domini"/><HYP CONTENT="-"/></TextLine>
<TextLine><String CONTENT="MDCCLII"/></TextLine></TextBlock></PrintSpace></Page></Layout></alto>"""
PAGE = b"""<?xml version="1.0"?><PcGts xmlns="http://schema.primaresearch.org/PAGE/gts/pagecontent/2019-07-15">
<Page><TextRegion><TextLine><TextEquiv><Unicode>In nomine Domini</Unicode></TextEquiv></TextLine>
<TextLine><Word><TextEquiv><Unicode>amen</Unicode></TextEquiv></Word></TextLine></TextRegion></Page></PcGts>"""


def test_ocr_xml_text():
    from engine.domains.humanities.history import documents

    assert documents.ocr_xml_text(ALTO) == ("ALTO", "Anno Domini-\nMDCCLII")
    assert documents.ocr_xml_text(PAGE) == ("PAGE", "In nomine Domini\namen")
    with pytest.raises(documents.DocumentError, match="not ALTO or PAGE"):
        documents.ocr_xml_text(b"<html/>")


def test_offline_wikipedia_not_ready_and_fake_archive(tmp_path, monkeypatch):
    from engine.domains.humanities.history import kiwix

    with pytest.raises(kiwix.KiwixError, match="ONLY with the user's explicit permission") as missing:
        kiwix.open_archive("")
    assert "explicit permission" in str(missing.value)
    zim = tmp_path / "wiki.zim"
    zim.write_bytes(b"ZIM")
    monkeypatch.setitem(sys.modules, "libzim", None)
    monkeypatch.setitem(sys.modules, "libzim.reader", None)
    with pytest.raises(kiwix.KiwixError, match="libzim library is not installed"):
        kiwix.open_archive(str(zim))

    class Entry:
        title = "Giuseppe Garibaldi"

        def get_item(self):
            return types.SimpleNamespace(content=memoryview(b"<p>Nato a <b>Nizza</b> nel 1807.</p><script>x</script>"))

    archive = types.SimpleNamespace(has_entry_by_path=lambda p: p == "Giuseppe_Garibaldi",
                                    get_entry_by_path=lambda p: Entry(), has_entry_by_title=lambda t: False)
    assert kiwix.article(archive, "Giuseppe Garibaldi") == ("Giuseppe Garibaldi", "Nato a Nizza nel 1807.")
    with pytest.raises(kiwix.KiwixError, match="no article"):
        kiwix.article(types.SimpleNamespace(has_entry_by_path=lambda p: False, has_entry_by_title=lambda t: False),
                      "Nobody")


class FakeSession:
    def __init__(self, answers):
        self.answers, self.calls = answers, []

    async def get(self, service, url, **options):
        self.calls.append((service, url, options.get("params")))
        for key, value in self.answers.items():
            if key in url:
                return types.SimpleNamespace(json=lambda value=value: value)
        raise AssertionError(url)


def test_source_parsers():
    from engine.domains.humanities.history import sources

    session = FakeSession({
        "w/api.php": {"query": {"search": [{"title": "Spedizione dei Mille", "snippet": "<b>1860</b> spedizione"}]}},
        "page/summary": {"extract": "La spedizione dei Mille fu..."}})
    text, links = asyncio.run(sources.wikipedia(session, "mille", "it"))
    assert links == [("https://it.wikipedia.org/wiki/Spedizione_dei_Mille", "Spedizione dei Mille")]
    assert "1860 spedizione" in text and "tertiary source" in text
    with pytest.raises(sources.SourceError):
        asyncio.run(sources.wikipedia(session, "x", "it; drop"))
    claim = {"mainsnak": {"datavalue": {"value": {"time": "+1807-07-04T00:00:00Z", "precision": 11,
                                                   "calendarmodel": "http://www.wikidata.org/entity/Q1985727"}}},
             "rank": "normal", "references": [{}]}
    old = {"mainsnak": {"datavalue": {"value": {"time": "-0044-03-15T00:00:00Z", "precision": 11,
                                                 "calendarmodel": "http://www.wikidata.org/entity/Q1985786"}}}}
    session = FakeSession({"EntityData": {"entities": {"Q1": {"labels": {"en": {"value": "Garibaldi"}},
                                                               "claims": {"P569": [claim], "P570": [old]}}}}})
    text, links = asyncio.run(sources.wikidata(session, "q1"))
    assert "birth (P569): 1807-07-04 (day, Gregorian); rank normal; 1 reference(s)" in text
    assert "death (P570): 15-03 44 BC (day, Julian)" in text and links[-1][0] == "https://www.wikidata.org/wiki/Q1"
    assert sources.wikidata_time({"time": "+1800-00-00T00:00:00Z", "precision": 7}).startswith("1800 (century")
    session = FakeSession({"advancedsearch": {"response": {"numFound": 1, "docs": [
        {"identifier": "storiaditalia01", "title": "Storia d'Italia", "year": "1890", "creator": ["Cantù"]}]}}})
    text, links = asyncio.run(sources.internet_archive(session, "storia d'italia"))
    assert links[0][0] == "https://archive.org/details/storiaditalia01" and "Cantù" in text
    with pytest.raises(sources.SourceError, match="API key"):
        asyncio.run(sources.europeana(session, "x", ""))
    session = FakeSession({"europeana": {"totalResults": 1, "items": [
        {"title": ["Mappa"], "guid": "https://www.europeana.eu/item/1?utm=x", "dataProvider": ["Archivio"],
         "rights": ["http://creativecommons.org/publicdomain/mark/1.0/"], "year": ["1700"]}]}})
    text, links = asyncio.run(sources.europeana(session, "mappa", "KEY"))
    assert links == [("https://www.europeana.eu/item/1", "Mappa")] and "publicdomain" in text
    assert session.calls[0][2]["wskey"] == "KEY"
