"""The tracker kind (kinds/tracker.py, tracker_text.py): a long list read from Markdown or JSON, cleaned, drawn as an
escaped page (tally bars, status chips, search, index, the list), its Markdown kept as the source, and its exports."""

from __future__ import annotations

import csv
import io
import json

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.kinds import kind_code
from engine.assistant.artifacts.kinds.tracker import KIND, load, normalize, read
from engine.assistant.artifacts.kinds.tracker_text import looks_like_id, parse, to_markdown
from tests.support.kind_pages import texts as kind_texts

TODO_LIKE = """# Release plan

What is left before the release.

*Read the rules first.*

## 1. Our work

### 1.1 Foundations

*Everything after this builds on it.*

#### SEC — Security

1. ⬜ SEC-1 — Rotate the `secret` keys <now>
2. ✅ SEC-2 — Audit log (done, kept for the record)
3. ⚠️ I213 A2 — Measure the start-up
   it takes about 2 s today
4. ❓ PI12 / PI13 — Pick a licence

## 2. Decisions

5. 🚫 F090 — On hold by his choice
- [ ] buy milk
- [x] write the report
- [blocked] wait for the parts
"""


def test_markdown_items_statuses_ids_notes_and_groups():
    data = parse(TODO_LIKE)
    assert data["title"] == "Release plan" and data["summary"] == "What is left before the release."
    numbers = [(item["number"], item["status"], item["id"]) for item in data["items"]]
    assert numbers == [(1, "open", "SEC-1"), (2, "done", "SEC-2"), (3, "verify", "I213 A2"),
                       (4, "waiting", "PI12 / PI13"), (5, "hold", "F090"), (6, "open", ""), (7, "done", ""),
                       (8, "blocked", "")]
    first = data["items"][0]
    assert first["text"] == "Rotate the `secret` keys <now>"
    assert (first["part"], first["phase"], first["section"]) == ("1. Our work", "1.1 Foundations", "SEC — Security")
    assert data["items"][2]["text"] == "Measure the start-up it takes about 2 s today"     # the continuation line
    assert data["items"][4]["part"] == "2. Decisions" and data["items"][4]["phase"] == ""
    assert data["notes"] == [{"at": "", "text": "Read the rules first."},
                             {"at": "1.1 Foundations", "text": "Everything after this builds on it."}]
    assert [item["id"] for item in parse(TODO_LIKE, skip=("done",))["items"]][:2] == ["SEC-1", "I213 A2"]


def test_ids_are_codes_never_ordinary_words():
    for code in ("UNS-1", "I213 A2", "PI12 / PI13", "TRK-2", "I214 (1)", "I217 M1 d", "F090", "SEC-5"):
        assert looks_like_id(code), code
    for words in ("Buy milk", "The plan", "a", "Rotate the keys", ""):
        assert not looks_like_id(words), words
    assert parse("- Milk — two litres\n- Eggs\n- Bread")["items"][0] == {
        "number": 1, "status": "", "id": "", "text": "Milk — two litres", "part": "", "phase": "", "section": ""}


def test_normalize_reads_the_short_keys_and_bare_strings_and_cuts_bad_values():
    data = normalize({"title": "T", "items": [
        {"n": 7, "s": "owner", "id": "X-1", "t": "first", "sec": "S"}, "a bare line", {"text": ""}, 42,
        {"number": "nope", "status": "✅", "text": "x" * 9000}],
        "legend": {"parts": "Waiting for parts"}, "notes": {"S": ["note one", "note two"]}})
    items = data["items"]
    assert [(item["number"], item["status"]) for item in items] == [(7, "waiting"), (8, ""), (9, "done")]
    assert items[0]["section"] == "S" and len(items[2]["text"]) == 4000
    assert [entry["key"] for entry in data["legend"]] == ["waiting", "done", "parts"]
    assert data["notes"] == [{"at": "S", "text": "note one"}, {"at": "S", "text": "note two"}]


def test_validate_and_the_simple_source():
    assert KIND.validate({"tracker.json": json.dumps({"items": []})}) == []
    assert "tracker.json" in KIND.validate({})[0]
    assert KIND.validate({"tracker.json": '{"items": [1'})[0].startswith("tracker.json line 1")
    assert "no list item" in KIND.validate({"tracker.md": "just a sentence"})[0]
    assert KIND.validate({"tracker.md": "- one\n- two"}) == []
    assert read({"tracker.json": "```markdown\n- a\n- b\n```"})[1] == "md"


def test_markdown_given_as_the_entry_is_kept_as_tracker_md():
    files, removed = kinds.render_parts("tracker", {"tracker.json": "# Shopping\n\n- [ ] bread\n- [x] milk"}, "S")
    assert removed == ["tracker.json"] and files["tracker.md"].startswith(b"# Shopping")
    files, removed = kinds.render_parts("tracker", {"tracker.md": "- a", "tracker.json": json.dumps({"items": ["b"]})})
    assert removed == ["tracker.md"]                                      # a valid tracker.json wins


def test_the_page_is_escaped_self_contained_and_has_every_part(parse_html):
    source = {"tracker.md": TODO_LIKE + "\n9. ⬜ X-9 — <script>alert(1)</script> **bold** `a<b`\n"}
    files = kinds.render("tracker", source, "Fallback")
    html = files["index.html"].decode()
    parsed = parse_html(kind_code.inline_files(html, files))                   # the kind code: files of the version
    assert parsed.self_contained()
    assert "<script>alert(1)" not in html and "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "<strong>bold</strong>" in html and "<code>a&lt;b</code>" in html and "<code>secret</code>" in html
    assert "Rotate the <code>secret</code> keys &lt;now&gt;" in html
    assert parsed.count("li", **{"class": "tr-item"}) == 9 and parsed.count("button", **{"class": "tr-chip"}) == 5
    assert parsed.count("div", **{"class": "tr-row"}) == 2 and parsed.count("nav") == 1      # two parts, the index
    assert '<span id="tr-total">9</span>' in html and "<h1>Release plan</h1>" in html
    assert 'id="tr-q"' in html and 'data-t="Contents"' in html and '"carlegid-texts"' in "".join(parsed.scripts)
    texts = kind_texts(kind_code.inline_files(html, files))
    assert texts["it"]["To verify"] == "Da verificare" and texts["it"]["{count} items"] == "{count} voci"
    code = [script for script in parsed.scripts if "tr-item" in script and not script.lstrip().startswith("{")]
    assert len(code) == 1 and "innerHTML = item.original" in code[0]


def test_colours_are_checked_and_statuses_get_their_own_rules():
    data = normalize({"items": [{"text": "a", "status": "x1"}],
                      "legend": [{"key": "x1", "label": "Odd", "color": "red; } body { display: none"}]})
    assert data["legend"][0]["color"] in ("amber", "grey")
    html = kinds.render("tracker", {"tracker.json": json.dumps({
        "items": [{"text": "a", "status": "x1"}, {"text": "b", "status": "open"}],
        "legend": [{"key": "x1", "label": "My <b>label</b>", "color": "#12ab34"}]})})["index.html"].decode()
    assert ".st-0 { --c: var(--ink); }" in html and ".st-1 { --c: #12ab34; }" in html
    assert "My &lt;b&gt;label&lt;/b&gt;" in html and "body { display" not in html


def test_a_plain_list_has_no_chips_and_one_bar():
    html = kinds.render("tracker", {"tracker.md": "\n".join(f"- film {n}" for n in range(30))}, "Films")["index.html"]
    page = html.decode()
    assert 'class="tr-chips"' not in page and page.count('class="tr-row"') == 1 and "<h1>Films</h1>" in page
    assert "<nav" not in page                                             # no part or phase: no index


def test_exports_md_round_trip_csv_and_json():
    source = {"tracker.md": TODO_LIKE}
    md = kinds.export("tracker", "md", source, "Plan")
    assert md.ok and md.filename == "Plan.md"
    again = parse(md.content.decode())
    assert [(i["number"], i["status"], i["id"], i["text"], i["section"]) for i in again["items"]] == [
        (i["number"], i["status"], i["id"], i["text"], i["section"]) for i in load(source)["items"]]
    rows = list(csv.reader(io.StringIO(kinds.export("tracker", "csv", source, "Plan").content.decode())))
    assert rows[0] == ["number", "status", "id", "text", "part", "phase", "section"] and rows[1][:3] == ["1", "open", "SEC-1"]
    assert json.loads(kinds.export("tracker", "json", source, "Plan").content)["title"] == "Release plan"
    assert kinds.export("tracker", "html", source, "Plan").content.startswith(b"<!doctype html>")
    assert "## 1. Our work" in to_markdown(load(source)) and "*Read the rules first.*" in to_markdown(load(source))


def test_blank_is_an_empty_valid_list():
    blank = kinds.blank("tracker", "Ideas")
    assert json.loads(blank["tracker.json"]) == {"title": "Ideas", "items": []}
    assert KIND.validate(blank) == [] and b'<span id="tr-total">0</span>' in kinds.render("tracker", blank)["index.html"]


def test_done_is_green_and_to_verify_is_not():
    data = normalize({"items": [{"text": "a", "status": "done"}, {"text": "b", "status": "verify"}]})
    colours = {entry["key"]: entry["color"] for entry in data["legend"]}
    assert colours["done"] == "green" and colours["verify"] not in ("green", "teal")
