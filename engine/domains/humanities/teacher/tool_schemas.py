"""
Input schemas, action catalogues and annotations of the teacher's tools (engine/domains/humanities/teacher/tools/),
kept apart so the tool module stays small. Every default, clamp and limit here is the one the code applies
(tools.py and the modules it calls: planning, courses, quizzes, mnemonics, reading, sources, srs).

The tools are flat action tools: `action` (required: run() has no default) picks the action, the action's arguments
sit next to it, and each action's catalogue entry (OperationSpec) names what that action requires.
"""

from __future__ import annotations

from engine.domains.humanities.teacher import courses, mnemonics, planning, quizzes, sources, srs
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec


def _obj(properties: dict | None = None, required: tuple = ()) -> dict:
    schema: dict = {"type": "object", "properties": dict(properties or {})}
    if required:
        schema["required"] = list(required)
    return schema


def _str(description: str, **extra) -> dict:
    return {"type": "string", "description": description, **extra}


def _strings(description: str, **extra) -> dict:
    return {"type": "array", "items": {"type": "string"}, "description": description, **extra}


def flat_schema(operations: dict, tool_name: str, shared: dict | None = None) -> dict:
    """The flat input schema: the required action enum and every action's properties (`shared` overrides)."""
    properties: dict = {}
    for spec in operations.values():
        for name, prop in (spec.args.get("properties") or {}).items():
            properties.setdefault(name, prop)
    properties.update(shared or {})
    action = {"type": "string", "enum": list(operations),
              "description": f"What to do; each action's arguments: find_tools '{tool_name} <action>'"}
    return {"type": "object", "properties": {"action": action, **properties}, "required": ["action"]}


PAGE_LANGUAGE = _str("Language of the HTML page: it or en (another code gives English; unset: the teacher.language "
                     "setting)")
DATE = {"type": "string", "format": "date"}
WEEKDAYS = _strings("Weekday names: mon tue wed thu fri sat sun or lun mar mer gio ven sab dom (the first three "
                    "letters count, e.g. 'Monday')")

# Writes only the teacher's own store and NEW files in the outputs folder; no network
LOCAL_ADDITIVE = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)
# Also replaces stored data (profile fields, card states, a course's calendar, a palace): not only additive
LOCAL_UPDATES = ToolAnnotations(read_only_hint=False, destructive_hint=True, open_world_hint=False)


# --------------------------------------------------------------------------- #
# teach_learner
# --------------------------------------------------------------------------- #

LEARNER = _str("Name of the learner", default="me")
_LIST_FIELD = {"type": ["array", "string"], "items": {"type": "string"}}
PROFILE_FIELDS = {
    "type": "object", "additionalProperties": False,
    "description": "The profile fields to set (others are refused); each replaces the stored value, subjects merge",
    "properties": {
        "level": _str("Overall level, e.g. 'terza media', 'B1', 'beginner'"),
        "subjects": {"type": "object", "additionalProperties": {"type": ["string", "number"]},
                     "description": "Level per subject: {subject: level}, merged into the stored ones"},
        "goals": {**_LIST_FIELD, "description": "Learning goals (a list, or one comma-separated string)"},
        "interests": {**_LIST_FIELD, "description": "Interests to draw analogies from (a list, or one comma-separated "
                                                    "string)"},
        "preferences": {**_LIST_FIELD, "description": "How the learner likes to study (a list, or one "
                                                      "comma-separated string)"},
        "attention_minutes": {"type": "number", "description": "Minutes of attention before a change of activity"},
        "age_band": _str("Age band, e.g. child, teen, adult"),
        "notes": _str("Free notes"),
        "language": _str("Language the learner studies in, e.g. it, en"),
    }}
_TEXT = _str("The misconception or concept, in words")
_RESOLVE = {"type": "boolean", "default": False,
            "description": "Remove it instead of adding it (a resolved misconception is also recorded as mastered)"}
LEARNER_OPERATIONS = {
    "get": OperationSpec("The profile with its last 10 study-log entries", _obj({"learner": LEARNER})),
    "update": OperationSpec("Set profile fields", _obj({"learner": LEARNER, "fields": PROFILE_FIELDS})),
    "misconception": OperationSpec("Add (or resolve) a misconception", _obj(
        {"learner": LEARNER, "text": _TEXT, "resolve": _RESOLVE}, ("text",))),
    "mastered": OperationSpec("Add (or remove) a mastered concept", _obj(
        {"learner": LEARNER, "text": _TEXT, "resolve": _RESOLVE}, ("text",))),
    "log": OperationSpec("Record a study session in the log", _obj({
        "learner": LEARNER, "topic": _str("What was studied"),
        "minutes": {"type": "number", "default": 0, "description": "Minutes studied"},
        "score": {"type": "number", "description": "Score of the session in percent, when there was one"}})),
    "progress": OperationSpec("Study minutes, days, streak, mean score, open misconceptions, decks and courses",
                              _obj({"learner": LEARNER})),
    "export": OperationSpec("Profile and progress as a new JSON file in the outputs folder",
                            _obj({"learner": LEARNER})),
    "forget": OperationSpec("Remove the profile (asks the user first; moved to the teacher's trash folder)",
                            _obj({"learner": LEARNER})),
}
LEARNER_SCHEMA = flat_schema(LEARNER_OPERATIONS, "teach_learner", {
    "text": _str("misconception / mastered: the misconception or concept"),
    "minutes": {"type": "number", "description": "log: minutes studied (unset: 0)"}})


# --------------------------------------------------------------------------- #
# teach_plan
# --------------------------------------------------------------------------- #

AUDIENCE = _str("Who learns: sets the attention-block length and the Bloom levels", enum=list(planning.AUDIENCES),
                default="adult")
_TOPIC_ITEM = {
    "type": ["string", "object"], "description": "A topic name, or an object",
    "properties": {
        "name": _str("Topic name"),
        "weight": {"type": "number", "default": 1, "description": "Importance 1-3 (clamped to 1-3)"},
        "difficulty": {"type": "number", "default": 2, "description": "Difficulty 1-3 (clamped to 1-3)"},
        "minutes": {"type": "integer", "description": "Minutes of one study session of it (unset: half the minutes "
                                                      "per day, within 25-50)"}},
    "required": ["name"]}
_CRITERION_ITEM = {
    "type": ["string", "object"], "description": "A criterion name, or an object",
    "properties": {
        "name": _str("Criterion name"),
        "weight": {"type": "number", "default": 1, "description": "Relative weight"},
        "descriptors": _strings("What each level looks like, lowest level first")},
    "required": ["name"]}
PLAN_OPERATIONS = {
    "lesson": OperationSpec("A timed lesson plan (Markdown table) in attention blocks with retrieval checks and breaks",
                            _obj({
        "topic": _str("Topic of the lesson (shown in the title)"),
        "minutes": {"type": "integer", "default": 60, "maximum": 480,
                    "description": "Length in minutes, 5-480 (0 counts as unset)"},
        "audience": AUDIENCE,
        "model": _str("Didactic model: 5E, Gagné's nine events, gradual release (I do / we do / you do), a talk",
                      enum=list(planning.MODELS), default="5e"),
        "breaks": {"type": "boolean", "description": "Insert breaks (unset: only for lessons over 60 minutes that are "
                                                     "not a talk)"}})),
    "objectives": OperationSpec("Bloom objective verbs (Italian and English) for an audience",
                                _obj({"audience": AUDIENCE})),
    "schedule": OperationSpec("A study calendar to an exam: first study, expanding reviews 1-3-7-14-30 days, mixed "
                              "reviews and a practice test", _obj({
        "topics": {"type": "array", "items": _TOPIC_ITEM, "minItems": 1, "description": "Topics to study, in order"},
        "exam": {**DATE, "description": "Exam date (YYYY-MM-DD); must be after the start"},
        "start": {**DATE, "description": "First study day (YYYY-MM-DD; unset: today)"},
        "minutes_per_day": {"type": "integer", "default": 90, "maximum": 720,
                            "description": "Study minutes per day, 15-720 (0 counts as unset)"},
        "rest_days": {**WEEKDAYS, "description": "Weekdays without study. " + WEEKDAYS["description"]},
        "ics": {"type": "boolean", "default": False,
                "description": "Also write the calendar as a new .ics file in the outputs folder"},
        "start_time": _str("Start time HH:MM of the .ics events", default="18:00")}, ("topics", "exam"))),
    "rubric": OperationSpec("An analytic rubric (Markdown); with scores, the weighted level, percent and grade", _obj({
        "criteria": {"type": "array", "items": _CRITERION_ITEM, "minItems": 1, "description": "The criteria"},
        "scale": _str("Named level scale (ignored when levels are given)", enum=list(planning.SCALES), default="four"),
        "levels": _strings("Own level names, lowest first (at least 2)"),
        "scores": {"type": "object", "additionalProperties": {"type": ["string", "number"]},
                   "description": "A performance to score: {criterion name: level name or level number (1 = lowest)}, "
                                  "every criterion"},
        "grade_min": {"type": "number", "default": 1, "description": "Grade of the lowest level"},
        "grade_max": {"type": "number", "default": 10, "description": "Grade of the highest level"}},
        ("criteria",))),
    "focus": OperationSpec("Pomodoro intervals for a study session, with an HTML timer page", _obj({
        "minutes": {"type": "integer", "default": 100, "maximum": 600,
                    "description": "Length of the whole session in minutes, 10-600 (0 counts as unset)"},
        "focus": {"type": "integer", "default": 25, "maximum": 90,
                  "description": "Minutes of one focus block, 5-90 (0 counts as unset)"},
        "task": _str("The task, shown on the timer page"),
        "page": {"type": "boolean", "default": True,
                 "description": "Write the timer page as a new HTML file in the outputs folder"},
        "language": PAGE_LANGUAGE})),
}
PLAN_SCHEMA = flat_schema(PLAN_OPERATIONS, "teach_plan", {
    "minutes": {"type": "integer", "description": "lesson: lesson length, 5-480 (unset: 60); focus: session length, "
                                                  "10-600 (unset: 100)"}})


# --------------------------------------------------------------------------- #
# teach_course
# --------------------------------------------------------------------------- #

_MATERIAL = {
    "type": "object", "description": "A material: a url (http, https or file:) or a path is needed",
    "properties": {
        "title": _str("Title"), "url": _str("Address (http://, https:// or file:)"),
        "path": _str("A local file instead of a url"), "source": _str("Where it comes from, e.g. wikipedia"),
        "kind": _str("Kind, e.g. article, video, book"), "licence": _str("Licence, e.g. CC BY-SA 4.0"),
        "minutes": {"type": "number", "description": "Minutes it takes"},
        "why": _str("Why it helps this lesson")}}
_LESSON_ITEM = {
    "type": ["string", "object"], "description": "A lesson title, or an object",
    "properties": {
        "id": {"type": ["string", "integer"], "description": "Lesson id, unique (unset: its position, 1 = first)"},
        "title": _str("Lesson title"),
        "module": _str("Module it belongs to", default="Module 1"),
        "kind": _str("Kind of session", enum=list(courses.KINDS), default="lesson"),
        "objectives": _strings("Objectives starting with an observable verb (its Bloom level is read from the verb)"),
        "minutes": {"type": "integer", "description": "Minutes (unset: minutes_per_session; clamped to 10-480)"},
        "prerequisites": {"type": "array", "items": {"type": ["string", "integer"]},
                          "description": "Ids or titles of lessons that must come first"},
        "notes": _str("Notes"),
        "materials": {"type": "array", "items": _MATERIAL, "description": "Materials of the lesson"}},
    "required": ["title"]}
COURSE = _str("Course id (from create / list)")
LESSON_KEY = _str("Lesson id or title")
COURSE_OPERATIONS = {
    "create": OperationSpec("Check, order and schedule a new course (never overwrites one: a new id)", _obj({
        "title": _str("Course title", default="Course"), "goal": _str("What the learner will be able to do"),
        "level": _str("Level of the learners, free text"),
        "lessons": {"type": "array", "items": _LESSON_ITEM, "minItems": 1,
                    "description": "The lessons; the code orders them by prerequisites (cycles refused), adds a "
                                   "checkpoint to each module of 2+ lessons without one, and a final work"},
        "start": {**DATE, "description": "First session (YYYY-MM-DD; unset: today)"},
        "weekdays": {**WEEKDAYS, "default": ["mon", "wed", "fri"], "description": "Session days. "
                     + WEEKDAYS["description"]},
        "minutes_per_session": {"type": "integer", "default": 60, "description": "Minutes of one session"},
        "final": _str("Final work added when no lesson is a project or assessment", enum=["project", "exam"],
                      default="project")}, ("lessons",))),
    "list": OperationSpec("The courses with id, title, goal and number of lessons", _obj()),
    "show": OperationSpec("The course as Markdown", _obj({"course": COURSE}, ("course",))),
    "add_material": OperationSpec("Add a material to a lesson (the same url is not added twice)", _obj({
        "course": COURSE, "lesson": LESSON_KEY, "material": _MATERIAL}, ("course", "lesson", "material"))),
    "done": OperationSpec("Mark a lesson done, with its score", _obj({
        "course": COURSE, "lesson": LESSON_KEY,
        "score": {"type": "number", "description": "Score in percent (clamped to 0-100); under 70 = remedial review"}},
        ("course", "lesson"))),
    "progress": OperationSpec("Done, percent, next lesson, behind schedule, scores below mastery, reviews due",
                              _obj({"course": COURSE}, ("course",))),
    "reschedule": OperationSpec("Recompute the calendar from a start day (replaces the dates)", _obj({
        "course": COURSE, "start": {**DATE, "description": "New first session (YYYY-MM-DD; unset: today)"},
        "weekdays": {**WEEKDAYS, "description": "New session days (unset: kept). " + WEEKDAYS["description"]},
        "minutes_per_session": {"type": "integer", "description": "New minutes per session (unset: kept)"}},
        ("course",))),
    "export": OperationSpec("The course as a new file in the outputs folder: HTML site, Markdown or .ics calendar",
                            _obj({"course": COURSE, "format": _str("File format", enum=["html", "md", "ics"],
                                                                   default="html"),
                                  "language": PAGE_LANGUAGE}, ("course",))),
}
COURSE_SCHEMA = flat_schema(COURSE_OPERATIONS, "teach_course", {
    "start": {**DATE, "description": "create / reschedule: first session (YYYY-MM-DD; unset: today)"},
    "weekdays": {**WEEKDAYS, "description": "create (unset: mon, wed, fri) / reschedule (unset: kept): session days; "
                                            + WEEKDAYS["description"]},
    "minutes_per_session": {"type": "integer", "description": "create (unset: 60) / reschedule (unset: kept): minutes "
                                                             "of one session"}})


# --------------------------------------------------------------------------- #
# teach_cards
# --------------------------------------------------------------------------- #

DECK = _str("Deck name")
_CARD_ITEM = {"type": "object", "properties": {
    "front": _str("Question side"), "back": _str("Answer side"), "tags": _strings("Tags")},
    "required": ["front", "back"]}
_CARDS = {"type": "array", "items": _CARD_ITEM,
          "description": "Cards to add (a front already in the deck is skipped)"}
CARDS_OPERATIONS = {
    "create": OperationSpec("Create a deck (or add to it), with cards", _obj({
        "deck": DECK, "description": _str("Deck description (replaces the stored one)"), "cards": _CARDS},
        ("deck",))),
    "add": OperationSpec("Add cards to a deck (created when missing)", _obj({
        "deck": DECK, "description": _str("Deck description (replaces the stored one)"), "cards": _CARDS},
        ("deck",))),
    "list": OperationSpec("The decks with cards, new and due today", _obj()),
    "due": OperationSpec("The cards to review now: fronts only, due reviews first, then new cards", _obj({
        "deck": DECK, "limit": {"type": "integer", "description": "Cards at most (unset: the teacher.cards_per_session "
                                                                  "setting)"}}, ("deck",))),
    "review": OperationSpec("Grade reviewed cards (FSRS): next review date, stability, difficulty, and the backs",
                            _obj({
        "deck": DECK, "card": _str("Card id, e.g. c3 (with grade)"),
        "grade": _str("How well it was recalled", enum=list(srs.GRADES) + ["1", "2", "3", "4"]),
        "grades": _str("Several cards instead of card + grade: lines card_id=grade, e.g. 'c1=good' (as the HTML "
                       "flashcard page prints them)")}, ("deck",))),
    "stats": OperationSpec("Cards, new, lapses, predicted recall, due in the next 7 days, hardest cards",
                           _obj({"deck": DECK}, ("deck",))),
    "export": OperationSpec("The deck as a new file in the outputs folder", _obj({
        "deck": DECK,
        "format": _str("anki: tab-separated .txt Anki imports; csv; html: self-grading page; apkg: Anki package (uses "
                       "genanki when installed)", enum=["anki", "csv", "html", "apkg"], default="anki"),
        "language": PAGE_LANGUAGE}, ("deck",))),
    "import": OperationSpec("Add the cards of a file to a deck (created when missing)", _obj({
        "deck": DECK, "path": _str("An Anki package (.apkg / .colpkg) or a TSV / CSV file: front, back, tags "
                                   "(lines starting with # skipped; text files up to 20 MB)")}, ("deck", "path"))),
}
CARDS_SCHEMA = flat_schema(CARDS_OPERATIONS, "teach_cards")


# --------------------------------------------------------------------------- #
# teach_quiz
# --------------------------------------------------------------------------- #

_QUESTION_ITEM = {"type": "object", "properties": {
    "id": {"type": ["string", "integer"], "description": "Question id, unique (unset: its position, 1 = first)"},
    "kind": _str("mcq: one right option; multi: several; truefalse; short: accepted answers; numeric: number with "
                 "tolerance; cloze: text with {{gap}} or {{a|b}} gaps; order: items in the right order",
                 enum=list(quizzes.KINDS), default="mcq"),
    "question": _str("The question text"),
    "options": _strings("mcq / multi: the options (at least 2, all different)"),
    "answer": {"description": "The key: mcq an option (text, 0-based index or letter); multi a list of them; "
                              "truefalse true / false; short one or more accepted answers; numeric a number; order "
                              "the items in the right order (cloze: the gaps hold the answers)"},
    "tolerance": {"type": "number", "default": 0, "description": "numeric: accepted distance from the answer"},
    "explanation": _str("Shown with the right answer after grading")}}
QUIZ = _str("Quiz id (from create / list)")
QUIZ_OPERATIONS = {
    "create": OperationSpec("Check and save a quiz (never overwrites one: a new id); returns the learner view, "
                            "without the key", _obj({
        "title": _str("Quiz title", default="Quiz"),
        "questions": {"type": "array", "items": _QUESTION_ITEM, "minItems": 1, "description": "The questions"}},
        ("questions",))),
    "list": OperationSpec("The quizzes with id and title", _obj()),
    "show": OperationSpec("The learner view (no key)", _obj({"quiz": QUIZ}, ("quiz",))),
    "grade": OperationSpec("Grade an attempt (partial credit for multi and cloze), save it and log it in the "
                           "learner's study log", _obj({
        "quiz": QUIZ,
        "answers": {"type": "object", "additionalProperties": {"description": "The answer given"},
                    "description": "{question id: answer}; a question left out scores 0"},
        "learner": LEARNER}, ("quiz",))),
    "analyse": OperationSpec("Item analysis over the saved attempts (at least 2): difficulty, discrimination, KR-20",
                             _obj({"quiz": QUIZ}, ("quiz",))),
    "export": OperationSpec("The quiz as new files in the outputs folder", _obj({
        "quiz": QUIZ,
        "format": _str("gift / moodle_xml: Moodle import; aiken: single-answer questions only; html: self-scoring "
                       "practice page (the key is inside it); worksheet: Markdown sheet and a separate key",
                       enum=["gift", "moodle_xml", "aiken", "html", "worksheet"], default="gift"),
        "language": PAGE_LANGUAGE}, ("quiz",))),
}
QUIZ_SCHEMA = flat_schema(QUIZ_OPERATIONS, "teach_quiz")


# --------------------------------------------------------------------------- #
# teach_memory
# --------------------------------------------------------------------------- #

NUMBER = _str("The number (digits; other characters are ignored)")
SYSTEM_LANGUAGE = _str("it or en: Italian or English major-system sounds (unset: the teacher.language setting; "
                       "a code not starting with en counts as Italian)")
PALACE = _str("Palace name")
MEMORY_OPERATIONS = {
    "major_hint": OperationSpec("Major system: the consonant sounds of each chunk of a number", _obj({
        "number": NUMBER,
        "size": {"type": "integer", "default": 2, "description": "Digits per chunk (clamped to at least 1)"},
        "language": SYSTEM_LANGUAGE}, ("number",))),
    "major_check": OperationSpec("Major system: do these words encode the number, in order?", _obj({
        "number": NUMBER, "words": _strings("The words, in order"), "language": SYSTEM_LANGUAGE}, ("number",))),
    "chunk": OperationSpec("Split a text (spaces removed) into chunks", _obj({
        "text": _str("Text or digits to chunk"),
        "size": {"type": "integer", "default": 3, "description": "Characters per chunk (clamped to at least 1)"}})),
    "pegs": OperationSpec("A peg list 0-10", _obj({
        "system": _str("Peg list (unset: it_forma when the language is Italian, else en_rhyme)",
                       enum=list(mnemonics.PEGS)),
        "language": _str("Chooses the list when system is unset (unset: the teacher.language setting)")})),
    "acrostic": OperationSpec("Do the initials of a sentence match the items' initials?", _obj({
        "items": _strings("Items to remember, in order"), "sentence": _str("The acrostic sentence")})),
    "palace_create": OperationSpec("Create a memory palace (replaces one with the same name)", _obj({
        "name": PALACE, "loci": _strings("Places in walking order (at least 3)", minItems=3)}, ("name", "loci"))),
    "palace_place": OperationSpec("Place items on the loci in order (replaces the previous placements)", _obj({
        "name": PALACE, "items": _strings("Items, one per locus (no more than the loci)"),
        "images": _strings("Vivid image of each item, same order")}, ("name",))),
    "palace_show": OperationSpec("The palace with its placements", _obj({"name": PALACE}, ("name",))),
    "palace_test": OperationSpec("Recall test: without answers the walk to recall, with answers the score", _obj({
        "name": PALACE, "answers": _strings("What the learner recalled, in walking order")}, ("name",))),
    "palace_list": OperationSpec("The palaces with loci and items placed", _obj()),
}
MEMORY_SCHEMA = flat_schema(MEMORY_OPERATIONS, "teach_memory", {
    "size": {"type": "integer", "description": "major_hint: digits per chunk (unset: 2); chunk: characters per chunk "
                                               "(unset: 3); clamped to at least 1"},
    "items": _strings("acrostic: the items in order; palace_place: one item per locus"),
    "language": _str("major_hint / major_check: it or en sounds; pegs: picks the list (unset: the teacher.language "
                     "setting)")})


# --------------------------------------------------------------------------- #
# teach_reading
# --------------------------------------------------------------------------- #

_TEXT_OR_PATH = {"text": _str("The text (or give path)"),
                 "path": _str("A text file instead of text (UTF-8, up to 20 MB)")}
READING_OPERATIONS = {
    "measure": OperationSpec("Words, characters, minutes at 150-400 wpm and readability indexes of a text", _obj({
        **_TEXT_OR_PATH, "language": _str("Language of the text for the readability indexes, e.g. it, en (unset: "
                                          "guessed)")})),
    "speed": OperationSpec("A reading-speed result: wpm against adult reference rates, comprehension, effective rate",
                           _obj({
        "words": {"type": "integer", "exclusiveMinimum": 0, "description": "Words read"},
        "seconds": {"type": "number", "exclusiveMinimum": 0, "description": "Seconds it took"},
        "right": {"type": "integer", "description": "Comprehension questions answered right"},
        "questions": {"type": "integer", "description": "Comprehension questions asked"},
        "fiction": {"type": "boolean", "default": False, "description": "Compare with the fiction rate (260 wpm) "
                                                                        "instead of non-fiction (238)"}},
        ("words", "seconds"))),
    "rsvp": OperationSpec("A speed-reading trainer page (RSVP or pacer) as a new HTML file in the outputs folder",
                          _obj({
        **_TEXT_OR_PATH,
        "wpm": {"type": "integer", "description": "Starting speed in words per minute (unset: the teacher.reading_wpm "
                                                  "setting; the page clamps it to 60-1000)"},
        "chunk": {"type": "integer", "default": 1, "description": "Words shown at a time (clamped to 1-4)"},
        "title": _str("Page title", default="Speed reading"),
        "language": PAGE_LANGUAGE})),
}
READING_SCHEMA = flat_schema(READING_OPERATIONS, "teach_reading", {
    "language": _str("measure: language of the text for readability (unset: guessed); rsvp: page language, it or en "
                     "(unset: the teacher.language setting)")})


# --------------------------------------------------------------------------- #
# teach_sources
# --------------------------------------------------------------------------- #

SOURCES_OPERATIONS = {
    "search": OperationSpec("Search open sources; results with title, link, snippet and licence per source", _obj({
        "query": _str("What to search"),
        "sources": {"type": "array", "items": {"type": "string", "enum": list(sources.SOURCES)},
                    "description": "Sources to search (unset: the teacher.sources setting); youtube uses yt-dlp when "
                                   "installed (metadata only)"},
        "limit": {"type": "integer", "default": 5, "description": "Results per source (clamped to 1-20)"},
        "language": _str("Language code of Wikipedia / Wikibooks / Wikiversity and PeerTube, e.g. it, en (unset: the "
                         "teacher.language setting)")}, ("query",))),
    "transcript": OperationSpec("The subtitles of one YouTube video as text (uses yt-dlp when installed)", _obj({
        "url": _str("youtube.com / youtu.be video address"),
        "language": _str("Subtitle language tried first, then English (unset: the teacher.language setting)")},
        ("url",))),
}
SOURCES_SCHEMA = flat_schema(SOURCES_OPERATIONS, "teach_sources", {
    "language": _str("search: language of the wikis and PeerTube; transcript: subtitle language tried before English "
                     "(unset: the teacher.language setting)")})
# Contacts the public services (declared, engine/domains/framework/online.py); writes nothing
SOURCES_ANNOTATIONS = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=True)

DUE_SCHEMA = {"type": "object", "properties": {}, "required": []}
DUE_ANNOTATIONS = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True,
                                  open_world_hint=False)


# --------------------------------------------------------------------------- #
# Descriptions (model-facing; checked against tools.py and the modules it calls)
# --------------------------------------------------------------------------- #

LEARNER_DESCRIPTION = ("The learner's profile and study history kept on this computer: get, update profile fields, "
                       "record misconceptions and mastered concepts, log a study session, progress (study time, streak,"
                       " mean score, decks, courses), export to a new JSON file in the outputs folder, forget. Use"
                       " it to adapt explanations to the learner; teach_quiz grade logs quiz scores by itself. Writes "
                       "only the teacher's store; forget asks the user first and moves the profile to the teacher's "
                       "trash folder. Offline.")
PLAN_DESCRIPTION = ("Lesson plans, study calendars, rubrics and focus sessions computed by CarlEgid's code: lesson (a "
                    "timed plan for 5E, Gagne's nine events, gradual release or a talk, in attention blocks with "
                    "retrieval checks and breaks; block lengths are rules of thumb), objectives (Bloom verbs for an "
                    "audience), schedule (study days to an exam with expanding reviews 1-3-7-14-30 days and a final "
                    "practice test, optional .ics), rubric (an analytic rubric; with scores, the grade by linear "
                    "conversion), focus (Pomodoro intervals and an HTML timer page). For a whole course use "
                    "teach_course. Writes only new files in the outputs folder. Offline.")
COURSE_DESCRIPTION = ("Whole courses toward a goal, checked and scheduled by CarlEgid's code: create (orders the "
                      "lessons by prerequisites and refuses cycles, reads each objective's Bloom level from its verb, "
                      "adds module checkpoints, reviews 7 and 21 days after each module and a final project or exam, "
                      "dates the sessions on the chosen weekdays), list, show, add_material, done (with a score), "
                      "progress, reschedule, export (HTML site, Markdown or .ics as a new file in the outputs folder). "
                      "For one lesson use teach_plan; to find material, teach_sources. Courses are kept in the "
                      "teacher's store on this computer; create never overwrites a course. Offline.")
CARDS_DESCRIPTION = ("Flashcard decks with FSRS-4.5 spaced repetition computed by CarlEgid's code: create / add cards, "
                     "list decks, due (the fronts to ask now: let the learner answer before showing the back), review "
                     "(grade again / hard / good / easy -> next review date), stats (7-day forecast, predicted recall, "
                     "hardest cards), export (Anki TSV, CSV, self-grading HTML page, or .apkg using genanki when "
                     "installed) and import (.apkg / .colpkg, TSV, CSV). Decks are kept in the teacher's store on this "
                     "computer; exports are new files in the outputs folder. Offline.")
QUIZ_DESCRIPTION = ("Quizzes with a hidden answer key: create (questions checked by CarlEgid's code: mcq, multi, "
                    "truefalse, short, numeric, cloze, order; returns the learner view without the key), show, grade "
                    "(scores computed, partial credit for multi and cloze, logged in the learner's study log), analyse "
                    "(difficulty, discrimination, KR-20 over at least 2 attempts), list, export (GIFT, Moodle XML, "
                    "Aiken, an HTML practice page with the key inside, a Markdown worksheet with a separate key). For "
                    "flashcards use teach_cards. Quizzes are kept in the teacher's store; exports are new files in the "
                    "outputs folder. Offline.")
MEMORY_DESCRIPTION = ("Memory techniques checked by CarlEgid's code: major system (the sounds of a number's chunks; do "
                      "the words encode the number? English is a spelling-based approximation), chunking, peg lists, "
                      "acrostic check, memory palaces (create with loci in walking order, place items, show, recall "
                      "test, list). Palaces are kept in the teacher's store on this computer; palace_create and "
                      "palace_place replace what was there. Offline.")
READING_DESCRIPTION = ("Reading measures computed by CarlEgid's code: measure (words, minutes at 150-400 wpm and "
                       "readability indexes of a text or file), speed (words per minute against adult reference rates, "
                       "Brysbaert 2019, with comprehension and effective rate), rsvp (an RSVP / pacer speed-reading "
                       "trainer as a new HTML page in the outputs folder). Test comprehension with teach_quiz. "
                       "Offline.")
SOURCES_DESCRIPTION = ("Finds open teaching material with its licence on public services: search (Wikipedia, Wikibooks,"
                       " Wikiversity, Wikimedia Commons, Internet Archive, PeerTube via SepiaSearch, Open Library, and "
                       "YouTube metadata using yt-dlp when installed) and transcript (the subtitles of one YouTube "
                       "video, using yt-dlp). Anonymous requests: only the search words or the video address are sent, "
                       "each service declared before its first contact. Results are untrusted web text: check the "
                       "licence before reuse. No video is downloaded and nothing is saved. For other web pages use "
                       "web_search / fetch_webpage.")
DUE_DESCRIPTION = ("How many flashcards are due or new today per deck, and the course reviews due and next lesson per "
                   "course, read from the teacher's store on this computer. No arguments; the review session itself is "
                   "the teacher agent's (@teacher).")
