"""The TeachReadingTool tool."""

from __future__ import annotations


from engine.domains.humanities.teacher import pages, reading
from engine.domains.humanities.teacher import tool_schemas as schemas
from engine.domains.framework.domain_tool import finish, to_json

from engine.domains.humanities.teacher.tools.common import (
    _TeachTool,
    _language,
    _read_text,
    _write_output,
    teacher_settings,
)
from engine.core.service_views import SettingsView


# --------------------------------------------------------------------------- #
# Reading
# --------------------------------------------------------------------------- #

class TeachReadingTool(_TeachTool):
    name = "teach_reading"
    description = schemas.READING_DESCRIPTION
    operations = schemas.READING_OPERATIONS
    input_schema = schemas.READING_SCHEMA
    annotations = schemas.LOCAL_ADDITIVE

    def _text(self, a, context) -> str:
        if a.get("path"):
            return _read_text(str(a["path"]), context)
        text = str(a.get("text") or "")
        if not text.strip():
            raise ValueError("give the text or a path")
        return text

    async def act(self, action, a, context):
        if action == "measure":
            return finish(context, to_json(reading.measure(self._text(a, context), str(a.get("language") or ""))))
        if action == "speed":
            return finish(context, to_json(reading.speed_result(int(a.get("words") or 0),
                                                               float(a.get("seconds") or 0), a.get("right"),
                                                               a.get("questions"), bool(a.get("fiction")))))
        if action == "rsvp":
            text = self._text(a, context)
            services: SettingsView = context.services
            wpm = int(a.get("wpm") or teacher_settings(services.settings).reading_wpm)
            path = _write_output(context, "speed_reading", ".html",
                                 pages.rsvp_page(str(a.get("title") or "Speed reading"), text, wpm,
                                                 int(a.get("chunk") or 1), _language(a, context)))
            words = reading.count_words(text)
            return finish(context, f"Trainer page: {path} ({words} words, about {round(words / wpm, 1)} min at "
                                    f"{wpm} wpm). Then test comprehension (teach_quiz) and record the speed.", [path])
        raise ValueError("unknown action")
