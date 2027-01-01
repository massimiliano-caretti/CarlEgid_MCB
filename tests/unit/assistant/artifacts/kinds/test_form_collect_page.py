"""
A form that collects responses, driven in headless Chrome with real keys and clicks over a fake runtime bridge:
  - a respondent answers with the keyboard only: the errors come under their fields (aria-invalid, aria-describedby),
    Submit puts the focus on the first one, the answers sent have their types, the confirmation takes the focus,
    "Submit another response" starts again; nothing is kept per viewer and the editor's files never load for him;
  - the owner sees the Responses tab: the count, the summary (choices with their share, the rating's average), the
    table, a response deleted after asking twice in place, the CSV downloaded (BOM, quoting, no formula);
  - the owner turns a blank form into one that collects, with the new field types, and Save publishes form.md.
"""

from __future__ import annotations

import csv
import io

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.kinds.form_text import collecting, parse, problems
from tests.support.applice_browser import BRIDGE, browser, render, watch_errors

playwright = pytest.importorskip("playwright.sync_api")

FORM = """# Open day
Tell us you are coming
message: See you on Saturday!
field: who | Your name | text*(2, 40)
field: mail | E-mail | email*
field: lunch | Lunch | radio(Any, Vegetarian, Vegan)*
field: score | How excited? | rating*
field: days | Workshops | multi(Morning, Afternoon)
field: ok | I agree | check*
"""
FORM_API = """window.__sent = []; window.__responses = [];
Object.defineProperty(window, "carlegid", { configurable: true, writable: true, value: Object.assign(window.carlegid, {
  form: {
    submit: function (answers, files) { window.__sent.push({ answers: answers, files: Object.keys(files) });
      return Promise.resolve({ id: "r" + window.__sent.length, submitted_at: "2026-12-16T10:00:00+00:00" }); },
    responses: function () { return Promise.resolve({ responses: window.__responses, next: null,
      count: window.__responses.length, limit: 5000 }); },
    delete: function (id) { window.__responses = window.__responses.filter(function (r) { return r.id !== id; });
      return Promise.resolve(true); }
  } }) });"""
RESPONSES = """window.__responses = [
  { id: "r1", submitted_at: "2026-12-15T09:00:00+00:00", account: "a1", name: "First respondent",
    answers: { who: "=HYPERLINK(1)", mail: "one@example.org", lunch: "Vegan", score: 5, days: ["Morning"], ok: true } },
  { id: "r2", submitted_at: "2026-12-16T09:00:00+00:00", account: "a2", name: "Second, respondent",
    answers: { who: "Plain \\"quoted\\" name", mail: "two@example.org", lunch: "Vegan", score: 2, days: [], ok: true } }];"""


def _page(chrome, index, role, extra=""):
    page = chrome.new_page(locale="en-US", viewport={"width": 1200, "height": 900}, accept_downloads=True)
    errors = watch_errors(page)
    requested: list[str] = []
    page.on("request", lambda request: requested.append(request.url))
    page.add_init_script(BRIDGE.replace('role: "owner"', f'role: "{role}"') + FORM_API + extra)
    page.goto(index.as_uri())
    return page, errors, requested


def test_a_respondent_answers_with_the_keyboard_only(tmp_path):
    index = render(tmp_path / "page", "form", {"form.md": FORM}, "Open day")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page, errors, requested = _page(chrome, index, "viewer")
            page.locator("#f-who").wait_for()
            page.keyboard.press("Tab")                                          # into the first field
            assert page.evaluate("document.activeElement.id") == "f-who"
            page.keyboard.type("S")
            page.keyboard.press("Tab")
            page.keyboard.type("not-an-address")
            page.keyboard.press("Tab")                                          # leaves the e-mail: checked
            mail = page.locator("#f-mail")
            assert mail.get_attribute("aria-invalid") == "true"
            assert page.locator("#e-mail").inner_text().endswith("Enter a valid e-mail address")
            assert "e-mail" in mail.get_attribute("aria-describedby").split()
            page.locator("#f-mail").focus()
            page.keyboard.press("Enter")                                        # Submit with errors
            assert page.locator(".fm-status").inner_text() == "5 answers need attention"
            assert page.evaluate("document.activeElement.id") == "f-who"        # the first wrong answer
            assert page.locator("#e-who").inner_text().endswith("At least 2 characters")
            assert page.locator("#f-lunch").get_attribute("aria-invalid") == "true"
            page.keyboard.type("am")
            assert page.locator("#e-who").count() == 0                          # fixed as it is typed
            page.locator("#f-mail").fill("sam@example.org")
            page.locator("#f-lunch-0").focus()
            page.keyboard.press("ArrowDown")                                    # Vegetarian, with the arrows
            page.locator("#f-score-1").focus()
            page.keyboard.press("ArrowRight")
            page.keyboard.press("ArrowRight")
            page.keyboard.press("ArrowRight")                                   # 4 stars
            assert page.locator("#f-score .fm-lit").count() == 4
            page.locator("#f-days-1").focus()
            page.keyboard.press("Space")
            page.locator("#f-ok").focus()
            page.keyboard.press("Space")
            page.locator(".fm-submit").focus()
            page.keyboard.press("Enter")
            done = page.locator(".fm-done")
            done.wait_for()
            assert page.evaluate("document.activeElement.classList.contains('fm-done')")
            assert "See you on Saturday!" in done.inner_text() and page.locator(".fm-fields").is_hidden()
            sent = page.evaluate("window.__sent")
            assert sent == [{"answers": {"who": "Sam", "mail": "sam@example.org", "lunch": "Vegetarian", "score": 4,
                                         "days": ["Afternoon"], "ok": True}, "files": []}]
            page.locator(".fm-again").click()
            assert page.locator("#f-who").input_value() == "" and page.evaluate("document.activeElement.id") == "f-who"
            assert page.evaluate("Object.keys(window.__store)") == []           # nothing kept per viewer
            assert not any("_build/form-" in url for url in requested)          # no editor, no Responses tab
            assert page.locator(".fr-tabs").count() == 0 and errors == []
        finally:
            chrome.close()


def test_the_owner_reads_the_responses(tmp_path):
    index = render(tmp_path / "page", "form", {"form.md": FORM}, "Open day")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page, errors, requested = _page(chrome, index, "owner", RESPONSES)
            tab = page.get_by_role("tab", name="Responses 2")
            tab.wait_for()
            tab.click()
            panel = page.locator(".fr-panel")
            assert page.locator(".fm").is_hidden() and "2 responses" in panel.locator("h2").inner_text()
            lunch = panel.locator(".fr-card", has_text="Lunch")
            assert "Vegan" in lunch.inner_text() and "2 · 100%" in lunch.inner_text()
            assert "Average: 3.5 / 5" in panel.locator(".fr-card", has_text="How excited?").inner_text()
            rows = panel.locator("tbody tr")
            assert rows.count() == 2 and "Second, respondent" in rows.first.inner_text()      # newest first
            with page.expect_download() as waiting:
                panel.get_by_role("button", name="⤓ Download CSV").click()
            body = waiting.value.path().read_bytes()
            assert body.startswith(b"\xef\xbb\xbf")
            table = list(csv.reader(io.StringIO(body.decode("utf-8-sig"))))
            assert table[0][:3] == ["Submitted", "Account", "Your name"] and table[1][2] == "'=HYPERLINK(1)"
            assert table[2][1] == "Second, respondent" and table[2][2] == 'Plain "quoted" name'
            assert table[1][6] == "Morning" and table[1][7] == "Yes"
            rows.first.get_by_role("button", name="Delete the response").click()
            sure = page.get_by_role("button", name="Delete this response?")
            assert page.evaluate("document.activeElement.textContent") == "Delete this response?"
            sure.click()
            page.wait_for_function("document.querySelectorAll('.fr-panel tbody tr').length === 1")
            assert page.evaluate("window.__responses.map(function (r) { return r.id; })") == ["r1"]
            page.get_by_role("tab", name="Responses 1").press("ArrowLeft")      # back to the form with the keys
            assert page.locator(".fm").is_visible() and panel.is_hidden()
            assert errors == []
        finally:
            chrome.close()


def test_the_owner_makes_a_form_that_collects(tmp_path):
    index = render(tmp_path / "page", "form", kinds.blank("form", "Survey"), "Survey")
    with playwright.sync_playwright() as p:
        chrome = browser(p)
        try:
            page, errors, requested = _page(chrome, index, "owner")
            add = page.get_by_role("button", name="+ Add a field")
            add.wait_for()
            page.locator('[data-k="mode"]').select_option("collect")
            page.get_by_role("button", name="+ Add a field").click()
            page.keyboard.type("Your e-mail")
            page.locator('[data-k="f0-type"]').select_option("email")
            page.locator('[data-k="f0-required"]').check()
            page.get_by_role("button", name="+ Add a field").click()
            page.keyboard.type("Overall")
            page.locator('[data-k="f1-type"]').select_option("rating")
            page.locator('[data-k="f1-scale"]').select_option("10")
            page.get_by_role("button", name="+ Add a field").click()
            page.keyboard.type("Code")
            page.locator('[data-k="f2-pattern"]').fill("[A-Z]{3}")
            page.locator('[data-k="message"]').fill("Thanks a lot")
            page.evaluate("new Promise(function (r) { requestAnimationFrame(function () { requestAnimationFrame(r); }); })")
            assert page.locator(".fm-collect #f-overall .fm-point").count() == 10       # the live view
            page.locator(".fm-collect #f-your_e_mail").fill("x")
            page.locator(".fm-collect .fm-submit").click()
            assert page.locator(".fm-collect .fm-status").inner_text() == "One answer needs attention"
            page.locator(".fm-collect #f-your_e_mail").fill("a@example.org")
            page.locator(".fm-collect .fm-submit").click()
            assert page.locator(".fm-collect .fm-status").inner_text() == "This is a preview: nothing was sent"
            assert page.evaluate("window.__sent") == []
            page.get_by_role("button", name="Save").click()
            page.wait_for_function("window.__published.length > 0")
            text = page.evaluate("window.__published[0].files['form.md']")
            data = parse(text)
            assert collecting(data) and data["message"] == "Thanks a lot" and problems(data) == []
            assert [(f["id"], f["type"], f["required"]) for f in data["fields"]] == [
                ("your_e_mail", "email", True), ("overall", "rating", False), ("code", "text", False)]
            assert data["fields"][1]["max"] == 10 and data["fields"][2]["pattern"] == "[A-Z]{3}"
            assert errors == []
        finally:
            chrome.close()
