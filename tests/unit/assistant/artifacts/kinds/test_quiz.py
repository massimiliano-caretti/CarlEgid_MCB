"""The quiz kind (kinds/quiz.py, quiz_text.py): questions and flashcards, scored, progress kept per viewer."""

from __future__ import annotations

import json

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.kinds import quiz
from engine.assistant.artifacts.kinds.quiz_text import normalize, parse, to_markdown

QUIZ_MD = """# Planets

How well do you know them?

## Which planet is the largest?
- [ ] Mars
- [x] Jupiter
- [ ] Venus
> Jupiter is more than twice as massive as all the others together.

## Which are gas giants?
- [x] Jupiter
- [x] Saturn
- [ ] Earth

## Red planet
Mars

- Moon of Earth :: the Moon
"""


def test_markdown_questions_multi_answers_explanations_and_cards():
    data = parse(QUIZ_MD)
    assert data["title"] == "Planets" and data["summary"] == "How well do you know them?"
    first, second, card, pair = data["items"]
    assert first == {"type": "question", "text": "Which planet is the largest?", "choices": ["Mars", "Jupiter", "Venus"],
                     "answer": [1], "explain": "Jupiter is more than twice as massive as all the others together."}
    assert second["answer"] == [0, 1]
    assert card == {"type": "card", "front": "Red planet", "back": "Mars"}
    assert pair == {"type": "card", "front": "Moon of Earth", "back": "the Moon"}
    assert parse(to_markdown(data)) == data                                     # the Markdown round trip


def test_normalize_reads_what_a_model_writes():
    data = normalize({"title": "T", "questions": [
        {"question": "2+2?", "options": ["3", "4"], "answer": "4"},
        {"q": "Pick B", "choices": ["a", "b", "c"], "answer": "B"},
        {"q": "Index", "choices": ["a", "b"], "correct": 1},
        {"q": "Objects", "choices": [{"text": "x", "correct": True}, {"text": "y"}]},
        {"q": "No choices", "answer": "a card then"},
        {"q": ""}, "junk"],
        "cards": [{"term": "cat", "definition": "gatto"}, {"front": "only a front"}]})
    answers = [item.get("answer") for item in data["items"] if item["type"] == "question"]
    assert answers == [[1], [1], [1], [0]]
    cards = [item for item in data["items"] if item["type"] == "card"]
    assert cards == [{"type": "card", "front": "No choices", "back": "a card then"},
                     {"type": "card", "front": "cat", "back": "gatto"}]
    many = normalize({"items": [{"q": "x", "choices": [str(n) for n in range(15)], "answer": 0}]})
    assert len(many["items"][0]["choices"]) == 9                              # the keys 1-9


def test_the_page_is_escaped_self_contained_and_declares_storage(parse_html):
    files = kinds.render("quiz", {"quiz.md": QUIZ_MD.replace("Mars\n", "<b>Mars</b> & co\n", 1)}, title="x")
    html = files["index.html"].decode("utf-8")
    page = parse_html(html)
    assert page.self_contained() and "&lt;b&gt;Mars&lt;/b&gt; &amp; co" in html and "<b>Mars</b>" not in html
    assert page.count("li", **{"class": "qz-step"}) == 4 and page.count("button", **{"class": "qz-choice"}) == 6
    assert 'data-answer="0,1" data-many' in html and 'id="carlegid-texts"' in html
    assert "window.carlegid && window.carlegid.storage" in html                   # progress through the capability
    assert kinds.declared("quiz", None) == {"storage": True}
    assert html.count('class="qz-fallback"') == 4                                 # readable without the script


def test_markdown_given_as_the_entry_is_kept_as_quiz_md_and_a_json_wins():
    files = kinds.render("quiz", {"quiz.json": QUIZ_MD})
    assert files["quiz.md"].decode("utf-8") == QUIZ_MD and "quiz.json" not in files
    both = kinds.render_parts("quiz", {"quiz.json": json.dumps({"items": [{"front": "a", "back": "b"}]}),
                                       "quiz.md": QUIZ_MD})
    assert both[1] == ["quiz.md"]


def test_validate_exports_and_blank():
    assert kinds.KINDS["quiz"].validate({"quiz.md": "just words"})                # nothing to ask: told how
    assert kinds.KINDS["quiz"].validate({}) and not kinds.KINDS["quiz"].validate(kinds.blank("quiz", "Empty"))
    assert "This quiz has no questions yet." in kinds.render("quiz", kinds.blank("quiz", "Empty"))["index.html"].decode()
    source = {"quiz.md": QUIZ_MD}
    assert sorted(kinds.KINDS["quiz"].exports) == ["html", "json", "md"]
    exported = json.loads(kinds.export("quiz", "json", source).content)
    assert len(exported["items"]) == 4
    assert kinds.export("quiz", "md", source).content.decode().startswith("# Planets")
    assert quiz.signature(parse(QUIZ_MD)) != quiz.signature(parse(QUIZ_MD.replace("Venus", "Pluto")))


def test_the_words_of_a_request_name_the_new_kinds():
    from engine.assistant.artifacts.turn_intent import FORMATS, guess_kind
    from engine.tools.artifacts.publish_args import kind_of

    assert guess_kind("fammi un quiz sulla rivoluzione francese") == "quiz"
    assert guess_kind("make flashcards for my Spanish verbs") == "quiz"
    assert guess_kind("una presentazione con un quiz finale") == "slides"      # a deck stays a deck
    assert guess_kind("un'infografica sul consumo di caffè") == "infographic"
    assert kind_of("flashcards") == "quiz" and kind_of("infografica") == "infographic"
    assert "- [x]" in FORMATS["quiz"] and "stat:" in FORMATS["infographic"]


def test_short_answers_and_true_false_round_trip_through_markdown_and_json():
    text = ("# T\n\n## Capital of Italy?\n= Roma\n= Rome\n> Since 1871.\n\n## The Sun is a star.\n- [x] True\n"
            "- [ ] False\n\n## Front\nBack\n")
    data = parse(text)
    short, truth, card = data["items"]
    assert short == {"type": "short", "text": "Capital of Italy?", "accept": ["Roma", "Rome"], "explain": "Since 1871."}
    assert truth["choices"] == ["True", "False"] and truth["answer"] == [0]
    assert card == {"type": "card", "front": "Front", "back": "Back"}
    assert parse(to_markdown(data)) == data                                     # parse -> serialize -> parse
    edited = dict(data, items=[dict(short, accept=["Rome"]), truth, card])     # an edit, written back
    assert parse(to_markdown(edited)) == edited
    assert normalize(json.loads(json.dumps(data))) == data                      # the JSON form reads the same
    model = normalize({"items": [{"type": "short_answer", "question": "2+2?", "answer": "4"},
                                 {"type": "short", "q": "No answer"},
                                 {"q": "Still a card", "answer": "yes"}]})
    assert model["items"] == [{"type": "short", "text": "2+2?", "accept": ["4"], "explain": ""},
                              {"type": "card", "front": "Still a card", "back": "yes"}]
    page = kinds.render("quiz", {"quiz.md": text}, "T")["index.html"].decode()
    assert 'data-accept="[&quot;Roma&quot;, &quot;Rome&quot;]"' in page and 'class="qz-input"' in page


def test_the_page_carries_only_a_marker_and_the_editor_files_ride_in_the_version():
    files = kinds.render("quiz", {"quiz.md": QUIZ_MD}, "T")
    built = sorted(path for path in files if path.startswith("_build/"))
    assert [path.split(".")[0] for path in built] == ["_build/quiz-data", "_build/quiz-edit"]
    page = files["index.html"].decode()
    assert 'id="ce-edit"' in page and "CarlEgidEdit.mount" not in page          # the editor is not in the page
    data = files[built[0]].decode()
    assert data.startswith("window.CarlEgidEditData = ") and '"Planets"' in data
    exported = kinds.export("quiz", "html", {"quiz.md": QUIZ_MD}, "T").content.decode()
    assert 'id="ce-edit"' not in exported                                       # an export has no editor to load
