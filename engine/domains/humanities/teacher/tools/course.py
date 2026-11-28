"""The TeachCourseTool tool."""

from __future__ import annotations

from datetime import date

from engine.domains.humanities.teacher import courses, pages
from engine.domains.humanities.teacher.store import slug
from engine.domains.humanities.teacher import tool_schemas as schemas
from engine.domains.framework.domain_tool import finish, to_json

from engine.domains.humanities.teacher.tools.common import _TeachTool, _language, _store, _write_output


# --------------------------------------------------------------------------- #
# Courses
# --------------------------------------------------------------------------- #

class TeachCourseTool(_TeachTool):
    name = "teach_course"
    description = schemas.COURSE_DESCRIPTION
    operations = schemas.COURSE_OPERATIONS
    input_schema = schemas.COURSE_SCHEMA
    annotations = schemas.LOCAL_UPDATES

    def _load(self, store, a) -> tuple[str, dict]:
        key = slug(a.get("course") or "")
        course = store.read("courses", f"{key}.json") if key else None
        if not course:
            raise ValueError(f"no course {a.get('course')!r}; known: {', '.join(store.names('courses')) or 'none'}")
        return key, course

    async def act(self, action, a, context):
        store = _store(context)
        if action == "create":
            course = courses.build(str(a.get("title") or ""), str(a.get("goal") or ""), a.get("lessons") or [],
                                   str(a.get("start") or ""), a.get("weekdays") or ("mon", "wed", "fri"),
                                   int(a.get("minutes_per_session") or 60), str(a.get("level") or ""),
                                   str(a.get("final") or "project"), context.language)
            key = slug(course["title"])
            base, n = key, 2
            while store.read("courses", f"{key}.json"):
                key, n = f"{base}_{n}", n + 1
            course["id"] = key
            store.write(course, "courses", f"{key}.json")
            return finish(context, f"Course saved as {key!r}.\n\n" + courses.markdown(course))
        if action == "list":
            rows = []
            for key in store.names("courses"):
                course = store.read("courses", f"{key}.json") or {}
                rows.append({"id": key, "title": course.get("title"), "goal": course.get("goal"),
                             "lessons": len(courses.lessons(course)) if course.get("modules") else 0})
            return finish(context, to_json(rows) if rows else "No course yet.")
        key, course = self._load(store, a)
        if action == "show":
            return finish(context, courses.markdown(course))
        if action == "add_material":
            lesson = courses.add_material(course, str(a.get("lesson") or ""), a.get("material") or {})
            store.write(course, "courses", f"{key}.json")
            return finish(context, f"{lesson['title']}: {len(lesson['materials'])} materials")
        if action == "done":
            lesson = courses.mark_done(course, str(a.get("lesson") or ""), a.get("score"))
            store.write(course, "courses", f"{key}.json")
            return finish(context, f"Done: {lesson['title']}\n" + to_json(courses.progress(course)))
        if action == "progress":
            return finish(context, to_json(courses.progress(course)))
        if action == "reschedule":
            course["warnings"] = [w for w in course.get("warnings", []) if "longer than a session" not in w]
            if a.get("weekdays"):
                course["weekdays"] = a["weekdays"]
            if a.get("minutes_per_session"):
                course["minutes_per_session"] = int(a["minutes_per_session"])
            courses.schedule(course, str(a.get("start") or date.today().isoformat()))
            store.write(course, "courses", f"{key}.json")
            return finish(context, courses.markdown(course))
        if action == "export":
            fmt = str(a.get("format") or "html")
            if fmt == "html":
                path = _write_output(context, key, ".html", pages.course_page(course, _language(a, context)))
            elif fmt == "md":
                path = _write_output(context, key, ".md", courses.markdown(course))
            else:
                path = _write_output(context, key, ".ics", courses.ics(course))
            return finish(context, f"Exported: {path}", [path])
        raise ValueError("unknown action")
