"""The TeachQuizTool tool."""

from __future__ import annotations

from datetime import date, datetime

from engine.domains.humanities.teacher import pages, quizzes
from engine.domains.humanities.teacher.store import slug
from engine.domains.humanities.teacher import tool_schemas as schemas
from engine.tools.framework.base import ToolResult
from engine.domains.framework.domain_tool import finish, to_json

from engine.domains.humanities.teacher.tools.common import _TeachTool, _language, _store, _write_output


# --------------------------------------------------------------------------- #
# Quizzes
# --------------------------------------------------------------------------- #

class TeachQuizTool(_TeachTool):
    name = "teach_quiz"
    description = schemas.QUIZ_DESCRIPTION
    operations = schemas.QUIZ_OPERATIONS
    input_schema = schemas.QUIZ_SCHEMA
    annotations = schemas.LOCAL_ADDITIVE

    async def act(self, action, a, context):
        store = _store(context)
        if action == "create":
            questions, problems = quizzes.validate(a.get("questions") or [])
            if problems:
                return ToolResult.failure("fix these questions first:\n- " + "\n- ".join(problems))
            if not questions:
                raise ValueError("give the questions")
            key = slug(a.get("title") or "quiz")
            base, n = key, 2
            while store.read("quizzes", f"{key}.json"):
                key, n = f"{base}_{n}", n + 1
            store.write({"id": key, "title": a.get("title") or "Quiz", "questions": questions, "attempts": [],
                         "created": date.today().isoformat()}, "quizzes", f"{key}.json")
            return finish(context, f"Quiz {key!r} saved (key hidden). Learner view:\n"
                           + to_json(quizzes.student_view(questions)))
        if action == "list":
            rows = [{"id": k, "title": (store.read("quizzes", f"{k}.json") or {}).get("title")}
                    for k in store.names("quizzes")]
            return finish(context, to_json(rows) if rows else "No quiz yet.")
        key = slug(a.get("quiz") or "")
        quiz = store.read("quizzes", f"{key}.json") if key else None
        if not quiz:
            raise ValueError(f"no quiz {a.get('quiz')!r}")
        if action == "show":
            return finish(context, to_json(quizzes.student_view(quiz["questions"])))
        if action == "grade":
            result = quizzes.grade(quiz["questions"], a.get("answers") or {})
            result["learner"] = str(a.get("learner") or "me")
            result["date"] = datetime.now().isoformat()[:16]
            quiz["attempts"].append(result)
            store.write(quiz, "quizzes", f"{key}.json")
            profile = store.learner(result["learner"])
            profile.setdefault("log", []).append({"date": result["date"], "topic": f"quiz: {quiz['title']}",
                                                  "minutes": 0, "score": result["percent"]})
            store.save_learner(profile)
            return finish(context, to_json(result))
        if action == "analyse":
            return finish(context, to_json(quizzes.item_analysis(quiz["questions"], quiz["attempts"])))
        if action == "export":
            fmt = str(a.get("format") or "gift")
            if fmt == "gift":
                paths = [_write_output(context, key, ".gift.txt", quizzes.to_gift(quiz["questions"], quiz["title"]))]
                note = "Moodle: Question bank > Import > GIFT"
            elif fmt == "moodle_xml":
                text, skipped = quizzes.to_moodle_xml(quiz["questions"], quiz["title"])
                paths = [_write_output(context, key, ".moodle.xml", text)]
                note = "Moodle: Question bank > Import > Moodle XML" + (
                    f"; skipped (no Moodle type): {', '.join(skipped)}" if skipped else "")
            elif fmt == "aiken":
                text, skipped = quizzes.to_aiken(quiz["questions"])
                paths = [_write_output(context, key, ".aiken.txt", text)]
                note = f"Aiken holds single-answer questions only; skipped: {', '.join(skipped)}" if skipped else ""
            elif fmt == "html":
                paths = [_write_output(context, key, ".html",
                                       pages.quiz_page(quiz["title"], quiz["questions"], _language(a, context)))]
                note = "self-scoring practice page (the key is inside it: not for exams)"
            else:
                sheet, answer_key = quizzes.worksheet(quiz["questions"], quiz["title"])
                paths = [_write_output(context, key, ".md", sheet), _write_output(context, f"{key}_key", ".md",
                                                                                   answer_key)]
                note = "worksheet and its separate answer key"
            return finish(context, "Exported: " + ", ".join(map(str, paths)) + (f"\n{note}" if note else ""), paths)
        raise ValueError("unknown action")
