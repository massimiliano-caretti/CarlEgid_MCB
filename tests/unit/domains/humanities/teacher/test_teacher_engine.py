"""
The teacher agent's engine (engine/domains/humanities/teacher): FSRS spaced repetition, lesson timing, study calendars, rubrics, focus
plans, quiz validation / grading / item analysis / exports, memory techniques, reading speed, courses (prerequisites,
Bloom levels, checkpoints, calendar, progress), the open-source search clients (mocked transport) and the offline
HTML pages. Expected values are computed independently of the code under test.
"""

from __future__ import annotations

import asyncio
import json
import re
from datetime import date

import httpx
import pytest

from engine.domains.humanities.teacher import courses, mnemonics, pages, planning, quizzes, reading, sources, srs
from engine.domains.humanities.teacher.store import TeachingStore


# --------------------------------------------------------------------------- #
# FSRS
# --------------------------------------------------------------------------- #

def test_fsrs_first_review_uses_the_default_weights():
    day = date(2026, 1, 1)
    for grade, weight in zip(("again", "hard", "good", "easy"), srs.W[:4]):
        state = srs.review(srs.CardState(), grade, day)
        assert state.stability == round(weight, 4) and state.reviews == 1 and state.last_review == "2026-01-01"
    good = srs.review(srs.CardState(), "good", day)
    assert good.difficulty == round(srs.W[4], 4)                      # D0(3) = w4
    assert good.due == "2026-01-05"                                   # S = 3.7145 days -> 4 days at 90 %


def test_fsrs_retrievability_and_interval():
    assert srs.retrievability(10, 10) == pytest.approx(0.9)          # R(S, S) = 0.9 by definition
    assert srs.interval_days(10, 0.9) == 10
    assert srs.interval_days(10, 0.8) > 10 > srs.interval_days(10, 0.95)
    with pytest.raises(ValueError):
        srs.interval_days(10, 1.0)


def test_fsrs_grades_order_and_lapses():
    day = date(2026, 1, 1)
    card = srs.review(srs.CardState(), "good", day)
    later = date(2026, 1, 5)
    dues = {g: srs.review(card, g, later).due for g in ("again", "hard", "good", "easy")}
    assert dues["again"] < dues["hard"] < dues["good"] < dues["easy"]
    lapsed = srs.review(card, "again", later)
    assert lapsed.lapses == 1 and lapsed.stability < card.stability and lapsed.difficulty > card.difficulty
    assert srs.review(card, 4, later).difficulty < card.difficulty    # easy lowers the difficulty
    assert srs.preview(card, later)["good"] == dues["good"]
    with pytest.raises(ValueError):
        srs.review(card, "perfect", later)


def test_fsrs_due_and_recall():
    card = srs.review(srs.CardState(), "good", date(2026, 1, 1))
    assert not srs.is_due(card, date(2026, 1, 4)) and srs.is_due(card, date(2026, 1, 5))
    assert srs.is_due(srs.CardState())                                 # a new card is due now
    assert srs.recall_now(card, date(2026, 1, 1)) == pytest.approx(1.0)
    assert 0 < srs.recall_now(card, date(2026, 2, 1)) < 0.9


# --------------------------------------------------------------------------- #
# Planning
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("model", planning.MODELS)
@pytest.mark.parametrize("audience", planning.AUDIENCES)
def test_lesson_minutes_always_add_up(model, audience):
    for minutes in (5, 9, 17, 30, 45, 60, 61, 90, 120, 180, 240, 480):
        plan = planning.lesson_plan(minutes, audience, model)
        segments = plan["segments"]
        assert sum(s["minutes"] for s in segments) == minutes
        assert all(s["minutes"] >= 1 for s in segments)
        assert segments[0]["start_min"] == 0 and segments[-1]["end_min"] == minutes
        assert segments[0]["phase"] != "Break" and segments[-1]["phase"] != "Break"
        teaching = [s for s in segments if s["phase"] not in ("Break", "Retrieval check")]
        assert all(s["minutes"] <= plan["attention_block_min"] for s in teaching if "/" in s["phase"])


def test_lesson_breaks_checks_and_verbs():
    plan = planning.lesson_plan(90, "teen", "5e")
    phases = [s["phase"] for s in plan["segments"]]
    assert phases.count("Break") == 1 and "Retrieval check" in phases
    assert plan["attention_block_min"] == 15 and "rule of thumb" in plan["attention_note"]
    assert "Break" not in [s["phase"] for s in planning.lesson_plan(90, "adult", "talk")["segments"]]
    assert "Break" not in [s["phase"] for s in planning.lesson_plan(45, "child", "gagne")["segments"]]
    assert planning.lesson_plan(30, "child", "5e")["attention_block_min"] == 10
    assert plan["objective_levels"] == ["understand", "apply", "analyze"]
    assert "spiegare" in plan["objective_verbs"]["understand"]["it"]
    assert "| 0-" in planning.lesson_markdown(plan, "photosynthesis")
    for bad in ((3, "adult", "5e"), (60, "toddler", "5e"), (60, "adult", "lecture")):
        with pytest.raises(ValueError):
            planning.lesson_plan(*bad)


def test_study_schedule_spacing_rest_days_and_final_test():
    schedule = planning.study_schedule([{"name": "Algebra", "weight": 3, "difficulty": 3}, "Geometria",
                                        "Probabilità"], "2026-11-10", start="2026-10-11", minutes_per_day=90,
                                       rest_days=["sun"])
    days = schedule["days"]
    assert all(date.fromisoformat(d["date"]).weekday() != 6 for d in days)           # no Sunday
    assert all("2026-10-11" <= d["date"] < "2026-11-10" for d in days)               # before the exam
    assert all(d["minutes"] <= 90 for d in days)
    assert days[-1]["tasks"][0]["kind"] == "practice_test"
    study = {t["topic"]: d["date"] for d in reversed(days) for t in d["tasks"] if t["kind"] == "study"}
    reviews = [(t["topic"], d["date"]) for d in days for t in d["tasks"] if t["kind"] == "review"]
    assert reviews and all(when > study[topic] for topic, when in reviews)           # reviews come after study
    algebra = sorted(when for topic, when in reviews if topic == "Algebra")
    gaps = [(date.fromisoformat(b) - date.fromisoformat(a)).days for a, b in zip(algebra, algebra[1:])]
    assert gaps == sorted(gaps)                                                        # expanding intervals
    assert sum(1 for d in days for t in d["tasks"] if t["kind"] == "study" and t["topic"] == "Algebra") == 5
    ics = planning.schedule_ics(schedule)
    assert ics.count("BEGIN:VEVENT") == len(days) and "\r\n" in ics and "DTSTART:20261012T180000" in ics


def test_study_schedule_errors_and_warnings():
    with pytest.raises(ValueError):
        planning.study_schedule(["A"], "2026-10-10", start="2026-10-11")
    with pytest.raises(ValueError):
        planning.study_schedule([], "2026-11-10", start="2026-10-11")
    tight = planning.study_schedule([{"name": f"T{i}", "weight": 3, "difficulty": 3} for i in range(6)],
                                    "2026-10-15", start="2026-10-11", minutes_per_day=30)
    assert tight["warnings"]


def test_rubric_and_score():
    data = planning.rubric(["Content", {"name": "Delivery", "weight": 2}], "it_competenze")
    assert data["levels"] == ["Iniziale", "Base", "Intermedio", "Avanzato"]
    assert [c["weight_percent"] for c in data["criteria"]] == [33.3, 66.7]
    score = planning.rubric_score(data, {"Content": "Avanzato", "Delivery": 2})
    # (1*4 + 2*2) / 3 = 2.667; (2.667 - 1) / 3 = 0.5556 -> grade 1 + 0.5556 * 9 = 6.0
    assert score["weighted_mean_level"] == 2.67 and score["percent"] == 55.6 and score["grade"] == 6.0
    assert planning.rubric_score(data, {"Content": 4, "Delivery": 4}, 18, 30)["grade"] == 30
    with pytest.raises(ValueError):
        planning.rubric_score(data, {"Content": 5, "Delivery": 1})
    with pytest.raises(ValueError):
        planning.rubric_score(data, {"Content": 1})
    assert "| Content | 33.3 % |" in planning.rubric_markdown(data)


def test_focus_plan():
    plan = planning.focus_plan(120)
    assert sum(i["minutes"] for i in plan["intervals"]) == 120 and plan["focus_blocks"] == 4
    assert [i["kind"] for i in plan["intervals"]][:2] == ["focus", "break"]
    long = planning.focus_plan(150)
    assert any(i["kind"] == "long_break" for i in long["intervals"])
    assert sum(i["minutes"] for i in long["intervals"]) == 150


# --------------------------------------------------------------------------- #
# Quizzes
# --------------------------------------------------------------------------- #

QUESTIONS = [
    {"kind": "mcq", "question": "2 + 2?", "options": ["3", "4", "5"], "answer": "4", "explanation": "two pairs"},
    {"kind": "truefalse", "question": "The Sun is a star", "answer": "vero"},
    {"kind": "numeric", "question": "pi to two decimals", "answer": 3.14, "tolerance": 0.01},
    {"kind": "cloze", "question": "Capital {{Roma|Rome}}, river {{Tevere|Tiber}}"},
    {"kind": "multi", "question": "even numbers", "options": ["1", "2", "4"], "answer": ["2", "4"]},
    {"kind": "order", "question": "order the planets from the Sun", "answer": ["Mercury", "Venus", "Earth"]},
    {"kind": "short", "question": "H2O is", "answer": ["acqua", "water"]},
]


def test_quiz_validation_problems():
    clean, problems = quizzes.validate(QUESTIONS)
    assert problems == [] and clean[0]["answer"] == [1] and clean[1]["answer"] is True
    _, problems = quizzes.validate([{"kind": "mcq", "question": "x", "options": ["a", "b"], "answer": ["a", "b"]},
                                    {"kind": "mcq", "question": "y", "options": ["a", "Tutte le precedenti"],
                                     "answer": "a"},
                                    {"kind": "mcq", "question": "z", "options": ["a", "b"], "answer": "c"},
                                    {"kind": "cloze", "question": "no gaps"}, {"kind": "essay", "question": "w"}])
    text = " ".join(problems)
    assert "exactly one" in text and "all / none" in text and "one of the options" in text
    assert "gaps" in text and "unknown kind" in text


def test_quiz_grading_each_kind():
    clean, _ = quizzes.validate(QUESTIONS)
    result = quizzes.grade(clean, {"1": "B", "2": True, "3": "3,141", "4": "Rome; Po", "5": ["B"],
                                   "6": "mercury, venus, earth", "7": "Àcqua"})
    scores = [q["score"] for q in result["questions"]]
    assert scores == [1.0, 1.0, 1.0, 0.5, 0.5, 1.0, 1.0]
    assert result["percent"] == round(100 * 6 / 7, 1) and result["to_review"] == ["4", "5"]
    assert result["questions"][0]["explanation"] == "two pairs"
    wrong = quizzes.grade(clean, {"5": ["A", "B", "C"]})
    assert wrong["questions"][4]["score"] == 0.5                       # 2 right - 1 wrong over 2
    empty = quizzes.grade(clean, {})
    assert empty["percent"] == 0.0                                      # an unanswered "false" is never right
    false_q, _ = quizzes.validate([{"kind": "truefalse", "question": "q", "answer": False}])
    assert quizzes.grade(false_q, {"1": ""})["score"] == 0 and quizzes.grade(false_q, {"1": "falso"})["score"] == 1


def test_student_view_hides_the_key():
    clean, _ = quizzes.validate(QUESTIONS)
    view = json.dumps(quizzes.student_view(clean))
    assert '"answer"' not in view and "Tevere" not in view and "_____" in view and "B) 4" in view


def test_item_analysis_and_reliability():
    clean, _ = quizzes.validate(QUESTIONS[:3])
    attempts = [quizzes.grade(clean, answers) for answers in (
        {"1": "B", "2": True, "3": 3.14}, {"1": "B", "2": True, "3": 9}, {"1": "A", "2": True, "3": 9},
        {"1": "B", "2": True, "3": 3.14}, {"1": "A", "2": True, "3": 1})]
    analysis = quizzes.item_analysis(clean, attempts)
    items = {i["id"]: i for i in analysis["items"]}
    assert items["2"]["difficulty_p"] == 1.0 and "too easy" in items["2"]["flag"]
    assert items["1"]["difficulty_p"] == 0.6 and items["1"]["discrimination_r"] > 0.5
    assert analysis["mean_percent"] == 66.7
    with pytest.raises(ValueError):
        quizzes.item_analysis(clean, attempts[:1])


def test_quiz_exports():
    clean, _ = quizzes.validate(QUESTIONS)
    gift = quizzes.to_gift(clean, "Test")
    assert "::1::2 + 2? {~3 =4 ~5}" in gift and "{TRUE}" in gift and "{#3.14:0.01}" in gift
    assert "{=Roma =Rome}" in gift and "~%50%2" in gift
    aiken, skipped = quizzes.to_aiken(clean)
    assert aiken.startswith("2 + 2?\nA. 3\nB. 4\nC. 5\nANSWER: B") and skipped == ["2", "3", "4", "5", "6", "7"]
    sheet, key = quizzes.worksheet(clean, "Quiz")
    assert "Tevere" not in sheet and "Roma; Tevere" in key and "3.14 ± 0.01" in key


# --------------------------------------------------------------------------- #
# Memory techniques and reading
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("word, digits", [
    ("matto", "31"), ("gatto", "71"), ("cielo", "65"), ("ciao", "6"), ("gnomo", "23"), ("figlio", "85"),
    ("scena", "62"), ("chiesa", "70"), ("pacco", "97"), ("taxi", "170"), ("bambola", "9395"), ("rete", "41")])
def test_major_system_italian(word, digits):
    assert mnemonics.word_digits(word, "it") == digits


@pytest.mark.parametrize("word, digits", [("phone", "82"), ("city", "01"), ("cat", "71"), ("judge", "616"),
                                          ("shoe", "6"), ("mother", "314"), ("tomato", "131")])
def test_major_system_english(word, digits):
    assert mnemonics.word_digits(word, "en") == digits


def test_major_check_hint_chunks_pegs_acrostic():
    result = mnemonics.check_words("3141", ["meta", "rete"])             # 31 + 41
    assert result["matches"] and result["encoded"] == "3141"
    bad = mnemonics.check_words("3141", ["mattita", "re"])
    assert not bad["matches"] and bad["first_mismatch_at"] == 2
    hint = mnemonics.encode_hint("1492", "it")
    assert hint["chunks"] == ["14", "92"] and hint["sounds"][0][0]["sounds"] == "t, d"
    assert mnemonics.chunks("3331234567", 3) == ["333", "123", "456", "7"]
    assert len(mnemonics.PEGS["en_rhyme"]) == 11 and mnemonics.PEGS["en_rhyme"][1] == "bun"
    assert mnemonics.acrostic_check(["Rosso", "Arancio", "Giallo"], "Resta a giocare")["matches"]
    assert not mnemonics.acrostic_check(["Rosso", "Verde"], "Resta a giocare")["matches"]


def test_palace_test():
    palace = {"placements": [{"locus": "door", "item": "milk"}, {"locus": "sofa", "item": "bread"},
                             {"locus": "lamp", "item": ""}]}
    result = mnemonics.palace_test(palace, ["Milk", "eggs"])
    assert result["right"] == 1 and result["total"] == 2 and result["percent"] == 50.0


def test_reading_measures_and_speed():
    text = "Il gatto dorme sul divano. " * 40
    measured = reading.measure(text, "it")
    assert measured["words"] == 200 and measured["minutes_at"]["238"] == round(200 / 238, 1)
    assert "gulpease" in measured["readability"]["indexes"]
    result = reading.speed_result(476, 120, right=8, questions=10)
    assert result["wpm"] == 238 and result["vs_reference_percent"] == 100
    assert result["comprehension_percent"] == 80 and result["effective_wpm"] == 190
    fast = reading.speed_result(1200, 60, right=5, questions=10)
    assert "skimming" in fast["note"] and "slow down" in fast["advice"]
    assert reading.split_for_rsvp("a b c d e", 2) == ["a b", "c d", "e"]
    assert [reading.orp_index(w) for w in ("a", "casa", "lettura", "fotosintesi", "elettroencefalogramma")] == \
        [0, 1, 2, 3, 4]
    with pytest.raises(ValueError):
        reading.speed_result(0, 10)


# --------------------------------------------------------------------------- #
# Courses
# --------------------------------------------------------------------------- #

LESSONS = [
    {"id": "a", "title": "Variabili", "module": "Basi", "objectives": ["spiegare cosa è una variabile"],
     "minutes": 45},
    {"id": "c", "title": "Funzioni", "module": "Basi", "objectives": ["scrivere funzioni"], "prerequisites": ["b"]},
    {"id": "b", "title": "Cicli", "module": "Basi", "objectives": ["applicare i cicli for"], "prerequisites": ["a"]},
    {"id": "d", "title": "Progetto gioco", "module": "Progetti", "kind": "project",
     "objectives": ["progettare un piccolo gioco"], "prerequisites": ["Funzioni"], "minutes": 60},
]


def test_course_order_checkpoints_levels_calendar():
    course = courses.build("Python", "write a game", LESSONS, start="2026-10-12", weekdays=["mon", "thu"],
                           minutes_per_session=60)
    titles = [l["title"] for l in courses.lessons(course)]
    assert titles == ["Variabili", "Cicli", "Funzioni", "Checkpoint: Basi", "Progetto gioco"]
    assert any("order changed" in w for w in course["warnings"])
    levels = {l["title"]: l["bloom"] for l in courses.lessons(course)}
    assert levels["Variabili"] == "understand" and levels["Cicli"] == "apply" and levels["Progetto gioco"] == "create"
    dates = [l["date"] for l in courses.lessons(course)]
    assert dates == sorted(dates) and all(date.fromisoformat(d).weekday() in (0, 3) for d in dates)
    assert course["start"] == "2026-10-12" and course["sessions"] == len(set(dates))
    assert len(course["reviews"]) == 4 and course["reviews"][0]["date"] == "2026-10-29"   # 22 Oct + 7 days
    assert not any(l["id"] == "final" for l in courses.lessons(course))                   # has its own project
    ics = courses.ics(course)
    assert ics.count("BEGIN:VEVENT") == 5 + 4 and ics == courses.ics(course).replace(
        re.search(r"DTSTAMP:\S+", ics).group(0), re.search(r"DTSTAMP:\S+", ics).group(0))


def test_course_errors_and_final_project():
    with pytest.raises(ValueError, match="cycle"):
        courses.build("x", "y", [{"id": "1", "title": "A", "prerequisites": ["2"]},
                                 {"id": "2", "title": "B", "prerequisites": ["1"]}])
    with pytest.raises(ValueError, match="unknown prerequisite"):
        courses.build("x", "y", [{"title": "A", "prerequisites": ["Z"]}])
    with pytest.raises(ValueError):
        courses.build("x", "y", [])
    course = courses.build("x", "y", [{"title": "A", "objectives": ["elencare i colori"]},
                                      {"title": "B", "objectives": ["ricordare i nomi"]}], start="2026-10-12")
    assert courses.lessons(course)[-1]["id"] == "final"
    assert any("never goes beyond" in w for w in course["warnings"])


def test_course_progress_materials_and_exports():
    course = courses.build("Python", "game", LESSONS, start="2026-10-12", weekdays=["mon", "thu"])
    courses.mark_done(course, "a", 85, "2026-10-12")
    courses.mark_done(course, "Cicli", 55, "2026-10-15")
    p = courses.progress(course, date(2026, 10, 30))
    assert p["done"] == 2 and p["percent"] == 40.0 and p["next"] == "Funzioni" and p["mean_score"] == 70.0
    assert p["below_mastery"] == [{"lesson": "Cicli", "score": 55.0}] and "remedial" in p["advice"]
    assert "Funzioni" in p["behind_schedule"] and len(p["reviews_due"]) == 1
    lesson = courses.add_material(course, "a", {"title": "Variables", "url": "https://example.org/v",
                                                "licence": "CC BY"})
    courses.add_material(course, "a", {"title": "again", "url": "https://example.org/v"})
    assert len(lesson["materials"]) == 1
    with pytest.raises(ValueError):
        courses.add_material(course, "a", {"title": "bad", "url": "javascript:alert(1)"})
    md = courses.markdown(course)
    assert "# Python" in md and "Variabili ✓" in md and "[Variables](https://example.org/v)" in md
    html = pages.course_page(course, "it")
    assert "Variables" in html and "https://example.org/v" in html and "Lezioni" in html


# --------------------------------------------------------------------------- #
# Open sources (mocked transport)
# --------------------------------------------------------------------------- #

def _handler(request: httpx.Request) -> httpx.Response:
    host = request.url.host
    if host.endswith("wikipedia.org") or host.endswith("wikiversity.org") or host.endswith("wikibooks.org"):
        assert request.url.params["srsearch"] == "fotosintesi"
        return httpx.Response(200, json={"query": {"search": [{"title": "Fotosintesi clorofilliana",
                                                               "snippet": "<span>la</span> fotosintesi", "wordcount": 900}]}})
    if host == "commons.wikimedia.org":
        return httpx.Response(200, json={"query": {"pages": {"1": {"index": 1, "title": "File:Photosynthesis.svg",
                                                                   "imageinfo": [{"url": "https://u/p.svg",
                                                                                  "descriptionurl": "https://c/p",
                                                                                  "mime": "image/svg+xml",
                                                                                  "extmetadata": {
                                                                                      "LicenseShortName": {"value": "CC BY-SA 3.0"},
                                                                                      "Artist": {"value": "<a>Daniel</a>"}}}]}}}})
    if host == "archive.org":
        return httpx.Response(200, json={"response": {"docs": [{"identifier": "lecture1", "title": "Plants",
                                                                "mediatype": "movies", "year": "1960"}]}})
    if host == "sepiasearch.org":
        return httpx.Response(200, json={"data": [{"name": "Photosynthesis explained", "url": "https://pt/v/1",
                                                   "duration": 330, "channel": {"displayName": "Science"},
                                                   "licence": {"label": "Attribution"}}]})
    if host == "openlibrary.org":
        return httpx.Response(200, json={"docs": [{"key": "/works/OL1W", "title": "Botany", "author_name": ["A"],
                                                   "ebook_access": "public"}]})
    return httpx.Response(404)


def test_sources_search_parses_every_source(monkeypatch):
    monkeypatch.setattr(sources, "TRANSPORT", httpx.MockTransport(_handler))
    result = asyncio.run(sources.search("fotosintesi", ["wikipedia", "wikiversity", "commons", "archive",
                                                        "peertube", "openlibrary", "youtube"], 3, "it"))
    r = result["results"]
    assert r["wikipedia"][0]["url"] == "https://it.wikipedia.org/wiki/Fotosintesi_clorofilliana"
    assert r["wikipedia"][0]["snippet"] == "la fotosintesi" and r["wikiversity"][0]["kind"] == "course"
    assert r["commons"][0]["licence"] == "CC BY-SA 3.0" and r["commons"][0]["author"] == "Daniel"
    assert r["commons"][0]["kind"] == "image" and r["archive"][0]["kind"] == "video"
    assert r["peertube"][0]["minutes"] == 5.5 and r["openlibrary"][0]["readable_online"] is True
    assert result["errors"] == {"youtube": "yt-dlp is not installed"} and "untrusted" in result["note"]


def test_sources_errors_are_per_source(monkeypatch):
    def handler(request):
        if request.url.host == "archive.org":
            return httpx.Response(500)
        return _handler(request)

    monkeypatch.setattr(sources, "TRANSPORT", httpx.MockTransport(handler))
    result = asyncio.run(sources.search("fotosintesi", ["wikipedia", "archive"], 3, "it"))
    assert "wikipedia" in result["results"] and "archive" in result["errors"]
    with pytest.raises(ValueError):
        asyncio.run(sources.search("  ", ["wikipedia"]))


def test_youtube_search_and_subtitles_parsing(monkeypatch):
    calls = []

    async def fake(executable, arguments, timeout):
        calls.append(arguments)
        return json.dumps({"entries": [{"id": "abc", "title": "Fotosintesi", "duration": 600, "channel": "Prof"}]})

    monkeypatch.setattr(sources, "_yt_dlp", fake)
    found = asyncio.run(sources.youtube_search("yt-dlp", "fotosintesi", 2))
    assert found[0]["url"] == "https://www.youtube.com/watch?v=abc" and found[0]["minutes"] == 10.0
    assert "ytsearch2:fotosintesi" in calls[0] and "--flat-playlist" in calls[0]
    vtt = "WEBVTT\nKind: captions\n\n00:00.000 --> 00:01.000\nCiao a tutti\n\n00:01.000 --> 00:02.000\n" \
          "Ciao a tutti\n<c>oggi</c> la fotosintesi\n"
    assert sources.vtt_text(vtt) == "Ciao a tutti oggi la fotosintesi"
    with pytest.raises(ValueError):
        asyncio.run(sources.youtube_transcript("yt-dlp", "https://evil.example/watch?v=1"))


# --------------------------------------------------------------------------- #
# Pages and store
# --------------------------------------------------------------------------- #

def test_pages_are_offline_and_escape_the_data():
    clean, _ = quizzes.validate(QUESTIONS)
    tricky = [{"id": "c1", "front": "</script><script>alert(1)</script>", "back": "x"}]
    for page in (pages.flashcards_page("Deck", tricky), pages.quiz_page("Quiz", clean, "en"),
                 pages.rsvp_page("Read", "uno due tre. quattro", 300, 2), pages.focus_page("F", planning.focus_plan(30)),
                 pages.course_page(courses.build("C", "g", LESSONS, start="2026-10-12"))):
        assert page.startswith("<!doctype html>") and "prefers-color-scheme:dark" in page
        assert not re.search(r"<(script|link)[^>]+(src|href)=[\"']?https?:", page)        # nothing from the web
        assert page.count("</script>") == page.count("<script") == 2 and "alert(1)</script>" not in page
    assert "Mostra risposta" in pages.flashcards_page("Deck", tricky, "it")


def test_store_writes_and_forget_goes_to_trash(tmp_path):
    store = TeachingStore(tmp_path, "Luca")
    profile = store.learner("Anna")
    profile["level"] = "beginner"
    store.save_learner(profile)
    assert store.learner("anna")["level"] == "beginner"
    assert store.forget_learner("Anna") and "anna" not in store.learners()
    trashed = list((tmp_path / "teaching" / "luca" / ".trash").rglob("learner_anna.json"))
    assert trashed and json.loads(trashed[0].read_text())["level"] == "beginner"
    assert not store.forget_learner("Nobody")


# --------------------------------------------------------------------------- #
# Anki packages and Moodle XML
# --------------------------------------------------------------------------- #

def make_apkg(path, notes, member="collection.anki21"):
    import sqlite3
    import zipfile

    database = path.with_suffix(".sqlite")
    connection = sqlite3.connect(database)
    connection.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY, flds TEXT, tags TEXT)")
    connection.executemany("INSERT INTO notes (flds, tags) VALUES (?, ?)",
                           [("\x1f".join(fields), tags) for fields, tags in notes])
    connection.commit()
    connection.close()
    with zipfile.ZipFile(path, "w") as archive:
        archive.write(database, member)
        archive.writestr("media", "{}")
    return path


def test_read_apkg(tmp_path):
    from engine.domains.humanities.teacher import anki

    package = make_apkg(tmp_path / "deck.apkg", [(("cane", "<b>dog</b>[sound:dog.mp3]"), " animals "),
                                                 (("gatto", "cat<br>(pet)"), ""), (("", "empty"), "")])
    cards = anki.read_apkg(package)
    assert cards == [{"front": "cane", "back": "dog", "tags": ["animals"]},
                     {"front": "gatto", "back": "cat\n(pet)", "tags": []}]
    new_format = make_apkg(tmp_path / "new.apkg", [(("a", "b"), "")], member="collection.anki21b")
    with pytest.raises(ValueError, match="Support older Anki versions"):
        anki.read_apkg(new_format)


def test_moodle_xml_export():
    import xml.etree.ElementTree as ET

    clean, _ = quizzes.validate(QUESTIONS)
    text, skipped = quizzes.to_moodle_xml(clean, "Scienze")
    root = ET.fromstring(text.split("\n", 1)[1])
    types = [q.get("type") for q in root.findall("question")]
    assert types == ["category", "multichoice", "truefalse", "numerical", "cloze", "multichoice", "shortanswer"]
    assert skipped == ["6"]                                           # order has no Moodle type here
    mcq = root.findall("question")[1]
    assert [a.get("fraction") for a in mcq.findall("answer")] == ["0", "100", "0"]
    assert mcq.find("single").text == "true"
    multi = root.findall("question")[5]
    assert [a.get("fraction") for a in multi.findall("answer")] == ["-100", "50", "50"]
    cloze = root.findall("question")[4].find("questiontext/text").text
    assert cloze == "Capital {1:SHORTANSWER:=Roma~=Rome}, river {1:SHORTANSWER:=Tevere~=Tiber}"
    assert root.findall("question")[3].find("answer/tolerance").text == "0.01"


def test_youtube_subtitles_one_language_at_a_time(monkeypatch):
    asked = []

    async def fake(executable, arguments, timeout):
        language = arguments[arguments.index("--sub-langs") + 1]
        asked.append(language)
        folder = arguments[arguments.index("-o") + 1].rsplit("/", 1)[0]
        if language.startswith("en"):
            from pathlib import Path
            Path(folder, "subs.en.vtt").write_text("WEBVTT\n\n00:00.000 --> 00:01.000\nhello class\n")
        return ""

    monkeypatch.setattr(sources, "_yt_dlp", fake)
    text = asyncio.run(sources.youtube_transcript("yt-dlp", "https://www.youtube.com/watch?v=abc", "it,en"))
    assert text == "hello class" and asked == ["it,it-orig", "en,en-orig"]

    async def limited(executable, arguments, timeout):
        raise RuntimeError("ERROR: Unable to download video subtitles for 'it': HTTP Error 429: Too Many Requests")

    monkeypatch.setattr(sources, "_yt_dlp", limited)
    with pytest.raises(RuntimeError, match="limiting requests"):
        asyncio.run(sources.youtube_transcript("yt-dlp", "https://youtu.be/abc", "it,en"))
