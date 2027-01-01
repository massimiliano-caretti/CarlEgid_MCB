"""The TeachPlanTool tool."""

from __future__ import annotations


from engine.domains.humanities.teacher import pages, planning
from engine.domains.humanities.teacher import tool_schemas as schemas
from engine.domains.framework.domain_tool import finish, to_json

from engine.domains.humanities.teacher.tools.common import _TeachTool, _language, _write_output


# --------------------------------------------------------------------------- #
# Planning
# --------------------------------------------------------------------------- #

class TeachPlanTool(_TeachTool):
    name = "teach_plan"
    description = schemas.PLAN_DESCRIPTION
    operations = schemas.PLAN_OPERATIONS
    input_schema = schemas.PLAN_SCHEMA
    annotations = schemas.LOCAL_ADDITIVE

    async def act(self, action, a, context):
        if action == "lesson":
            plan = planning.lesson_plan(int(a.get("minutes") or 60), str(a.get("audience") or "adult"),
                                        str(a.get("model") or "5e"), a.get("breaks"))
            return finish(context, planning.lesson_markdown(plan, str(a.get("topic") or "")))
        if action == "objectives":
            audience = str(a.get("audience") or "adult")
            if audience not in planning.AUDIENCES:
                raise ValueError(f"audience must be one of {', '.join(planning.AUDIENCES)}")
            levels = planning.BLOOM_RANGE[audience]
            return finish(context, to_json({level: {"it": planning.BLOOM[level][0], "en": planning.BLOOM[level][1]}
                                           for level in levels}))
        if action == "schedule":
            schedule = planning.study_schedule(a.get("topics") or [], str(a.get("exam") or ""),
                                               str(a.get("start") or ""), int(a.get("minutes_per_day") or 90),
                                               a.get("rest_days") or [])
            files = []
            if a.get("ics"):
                files.append(_write_output(context, "study_plan", ".ics",
                                           planning.schedule_ics(schedule, str(a.get("start_time") or "18:00"))))
            text = to_json(schedule)
            return finish(context, text + (f"\n\nCalendar: {files[0]}" if files else ""), files)
        if action == "rubric":
            data = planning.rubric(a.get("criteria") or [], str(a.get("scale") or "four"), a.get("levels"))
            text = planning.rubric_markdown(data)
            if a.get("scores"):
                score = planning.rubric_score(data, a["scores"], float(a.get("grade_min", 1)),
                                              float(a.get("grade_max", 10)))
                text += "\n\n" + to_json(score)
            return finish(context, text)
        if action == "focus":
            plan = planning.focus_plan(int(a.get("minutes") or 100), int(a.get("focus") or 25))
            files = []
            if a.get("page", True):
                files.append(_write_output(context, "focus_timer", ".html",
                                           pages.focus_page(str(a.get("task") or "Focus"), plan,
                                                            str(a.get("task") or ""), _language(a, context))))
            return finish(context, to_json(plan) + (f"\n\nTimer page (open it in a browser): {files[0]}"
                                                   if files else ""), files)
        raise ValueError("unknown action")
