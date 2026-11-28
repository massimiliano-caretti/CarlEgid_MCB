"""
Tools of the "presence" domain agent (engine/domains/everyday/presence/agent.py): every answer is computed by
engine/domains/everyday/presence from CarlEgid's own data and fixed rules, never written by the model.

  presence_here_now      the "here and now" of the user: part of the day, commitments (local calendar or an .ics
                         file), reminders, running work, today's talk
  presence_diary         the diary of the day: what was said (a part of the day, words, people), the promises, the
                         people named (also matched against a .vcf address book); also a keyword-only main-loop tool
                         ("cosa ti ho detto stamattina?" needs no delegation)
  presence_understand    the cues of an everyday message (self-corrections, unfinished sentences, references,
                         implied requests, irony, topic changes) + the check before answering (know / assume / ask)
  presence_nudges        what CarlEgid would say by itself now and why (nothing is sent)
  presence_consolidate   a day's stated preferences -> proposals the user confirms (never a memory without the OK)
  presence_evaluate      the scores of the everyday-dialogue test set (or the user's own set): measured improvement
  presence_diary_export  the diary of a day as Markdown or JSON in the chat's outputs folder (never over a file)
  presence_voice_tone    pitch / loudness / rhythm of a recording (Praat) compared with the user's own baseline;
                         opt-in (presence.tone_from_voice), never a diagnosis
"""

from __future__ import annotations

import asyncio  # noqa: F401
import json
from datetime import date, datetime, timedelta  # noqa: F401
from pathlib import Path

from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations
from engine.domains.framework.domain_tool import DomainTool, to_json  # noqa: F401
from engine.domains.everyday.presence.main_tools import (  # noqa: F401  (re-exported: every old name stays here)
    DAY, MAX_RESULT_CHARS, OFFLINE_READ, PresenceDiaryTool, _agent, _day, _json, _path, _PresenceTool)
from engine.core.service_views import SettingsView


class PresenceHereNowTool(_PresenceTool):
    name = "presence_here_now"
    description = ("The user's 'here and now' as JSON, from CarlEgid's own local data (no guessing, no network): "
                   "weekday and part of the day, commitments of the next presence.lookahead_hours from the local "
                   "calendar, reminders due, running work, today's talk from the diary; optionally the upcoming "
                   "events of an .ics file. For what was said earlier in detail: presence_diary. Reads only.")
    path_scope = "file_read"
    path_arguments = ("ics",)
    annotations = OFFLINE_READ
    input_schema = {"type": "object", "properties": {
        "hours": {"type": "number", "description": "Look-ahead for the events of the .ics file, hours (at least "
                                                   "0.5); omitted: setting presence.lookahead_hours"},
        "ics": {"type": "string", "description": "Optional calendar file (.ics) whose upcoming events are listed "
                                                 "too"}}, "required": []}

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.core.awareness.time_awareness import describe_datetime, local_now
        from engine.domains.everyday.presence import here_now

        now = local_now()
        services = context.services
        lines = here_now.situation(services, context.user_id, now)
        result = {"now": describe_datetime(now), "situation": [line[2:] for line in lines]}
        path = _path(arguments, context, "ics")
        if path is not None:
            hours = float(arguments.get("hours") or here_now.settings_of(services).lookahead_hours or 12)
            result["ics_events"] = here_now.ics_upcoming(path, now, now + timedelta(hours=max(hours, 0.5)))
        return ToolResult(_json(result))


class PresenceUnderstandTool(_PresenceTool):
    name = "presence_understand"
    description = ("Cues of an everyday message found by rules (self-correction with the corrected request, "
                   "unfinished sentence, reference to earlier talk resolved from today's diary, implied request, "
                   "irony, topic change, hesitation) + the check before answering: know / assume / ask. Fixed "
                   "pattern rules of CarlEgid's code: a cue can be missed or wrong. Returns JSON; reads only.")
    annotations = OFFLINE_READ
    input_schema = {"type": "object", "properties": {
        "text": {"type": "string", "description": "The user's message"},
        "known": {"type": "array", "items": {"type": "string"},
                  "description": "Facts already verified (from tools), listed as known"}}, "required": ["text"]}

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.core.awareness.time_awareness import local_now
        from engine.domains.everyday.presence import pragmatics, reflection, tone
        from engine.domains.everyday.presence.diary import diary_store
        from engine.domains.everyday.presence.here_now import settings_of

        text = str(arguments.get("text") or "")
        if not text.strip():
            raise ValueError("text is empty")
        settings = settings_of(context.services)
        now = local_now()
        topics = diary_store(context.services).recent_topics(context.user_id, now.date()) if settings.diary else []
        analysis = pragmatics.analyse(text, topics)
        known = [str(k) for k in arguments.get("known") or [] if str(k).strip()]
        result = {**analysis.to_dict(), "check": reflection.pre_answer(analysis, known).to_dict()}
        if settings.tone_from_text:
            result["tone"] = tone.text_cues(text, now)
        return ToolResult(_json(result))


class PresenceNudgesTool(_PresenceTool):
    name = "presence_nudges"
    description = ("What CarlEgid would say by itself now (calendar events about to start without their own "
                   "reminder) and whether it may speak (proactive setting, a pause, the minimum gap left); a dry run: "
                   "nothing is sent or changed. Returns JSON.")
    annotations = OFFLINE_READ
    input_schema = {"type": "object", "properties": {}, "required": []}

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        import time

        from engine.domains.everyday.presence import proactive
        from engine.domains.everyday.presence.diary import user_key
        from engine.domains.everyday.presence.here_now import settings_of

        services = context.services
        settings = settings_of(services)
        state = proactive.presence_state(services).user(user_key(context.user_id))
        now_ts = time.time()
        gap_left = float(settings.proactive_min_gap_minutes or 0) * 60 - (now_ts - float(state.get("last_nudge_at") or 0))
        return ToolResult(_json({
            "proactive_on": bool(settings.proactive),
            "candidates": [n.to_dict() for n in proactive.candidates(services, context.user_id)],
            "already_announced": len(state.get("announced") or []),
            "minimum_gap_left_s": max(int(gap_left), 0),
            "in_pause": proactive.in_pause(services, context.user_id, state, now_ts)}))


class PresenceEvaluateTool(_PresenceTool):
    name = "presence_evaluate"
    description = ("Measures the understanding of everyday speech on a test set of dialogues (built-in, or a JSON "
                   "file of the user's own lines): precision / recall per cue, exact corrections, right 'ask' "
                   "decisions, the misses. Scores presence_understand's rules; returns JSON, reads only.")
    path_scope = "file_read"
    annotations = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)
    input_schema = {"type": "object", "properties": {
        "path": {"type": "string", "description": "Optional JSON set {\"items\": [{\"text\", \"kinds\", \"ask\", "
                                                  "\"corrected\"}]}; omitted: the built-in set"}}, "required": []}

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.everyday.presence import dialogues

        return ToolResult(_json(dialogues.evaluate(dialogues.load(_path(arguments, context, "path")))))


class PresenceConsolidateTool(_PresenceTool):
    name = "presence_consolidate"
    description = ("Turns the preferences / corrections the user stated on a day into proposals waiting for the "
                   "user's OK in the memory panel (Save / Edit / Dismiss): nothing becomes a memory without it. A "
                   "proposal already pending is not repeated; the day is marked consolidated.")
    read_only = False
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)
    input_schema = {"type": "object", "properties": {"day": {**DAY, "default": "yesterday"}}, "required": []}

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.everyday.presence import proactive

        day = _day({"day": arguments.get("day") or "yesterday"})
        created = proactive.consolidate(context.services, context.user_id, day.isoformat(), context.conversation_id)
        return ToolResult(_json({"day": day.isoformat(), "proposals": [p["text"] for p in created],
                                 "note": "Shown to the user as proposals to confirm (memory panel)."}))


class PresenceDiaryExportTool(_PresenceTool):
    name = "presence_diary_export"
    description = ("Writes the diary of a day as a NEW Markdown or JSON file in the chat's outputs folder (never "
                   "over an existing file); fails when nothing was recorded that day. To read it: presence_diary.")
    read_only = False
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)
    input_schema = {"type": "object", "properties": {
        "day": {**DAY, "default": "today"},
        "format": {"type": "string", "enum": ["md", "json"], "default": "md", "description": "File format"}},
        "required": []}

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.everyday.presence.diary import diary_store, to_markdown
        from engine.tools.media.subtitles import unique_output

        day = _day(arguments)
        data = diary_store(context.services).read(context.user_id, day)
        if not data["entries"]:
            return ToolResult.failure(f"Nothing recorded on {day.isoformat()}.")
        json_format = str(arguments.get("format") or "md") == "json"
        target = unique_output(context.workspace / "outputs", f"diary_{day.isoformat()}",
                               ".json" if json_format else ".md")
        target.write_text(json.dumps(data, ensure_ascii=False, indent=1) if json_format else to_markdown(data),
                          encoding="utf-8")
        return ToolResult(f"Diary of {day.isoformat()} written to {target} ({len(data['entries'])} exchanges).")


class PresenceVoiceToneTool(_PresenceTool):
    name = "presence_voice_tone"
    description = ("Opt-in (setting presence.tone_from_voice): pitch, loudness and speaking rhythm of a voice "
                   "recording, measured with Praat (parselmouth, when installed; availability: see doctor) and "
                   "compared with the user's own baseline; to adapt the style only, never a diagnosis. "
                   "add_to_baseline stores the measures (not the audio) in CarlEgid's data.")
    annotations = ToolAnnotations(destructive_hint=False, open_world_hint=False)
    read_only = False
    path_scope = "file_read"
    input_schema = {"type": "object", "properties": {
        "path": {"type": "string", "description": "Recording (WAV, FLAC, MP3, AIFF; WebM / Ogg / M4A with FFmpeg)"},
        "add_to_baseline": {"type": "boolean", "default": False, "description": "Also keep these measures as a "
                                                                             "sample of the user's usual voice"}}, "required": ["path"]}

    def compute(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.framework import dependencies
        from engine.domains.everyday.presence import tone
        from engine.domains.everyday.presence.diary import user_key
        from engine.domains.everyday.presence.here_now import settings_of

        settings = settings_of(context.services)
        if not settings.tone_from_voice:
            return ToolResult.failure("Voice cues are off (presence.tone_from_voice): the user must turn them on "
                                      "in the settings first. Do not analyse the voice otherwise.")
        services: SettingsView = context.services
        problem = dependencies.require(_agent(), ["parselmouth"], services.settings)
        if problem:
            return ToolResult.failure(problem)
        path = _path(arguments, context, "path")
        if path is None or not path.is_file():
            raise ValueError("path: a recording that exists")
        import shutil
        import tempfile

        from engine.coding.workspace.scratch import scratch_dir

        # The FFmpeg conversion goes into a fresh folder of CarlEgid's own scratch, removed afterwards: it never
        # overwrites a file of the user (the converted name is fixed) nor leaves a copy of the voice behind
        work = Path(tempfile.mkdtemp(prefix="voice-tone-", dir=scratch_dir(context)))
        try:
            measures = tone.voice_measures(path, work)
        finally:
            shutil.rmtree(work, ignore_errors=True)
        app_settings = services.settings
        from engine.storage import media_places        # his own readings: his account's media

        baseline = tone.VoiceBaseline(media_places.user_file(
            media_places.PRESENCE_VOICE, Path(app_settings.paths.data_dir) / "presence" / "voice",
            f"{user_key(context.user_id)}.json", context.user_id))
        samples = baseline.samples()
        result = {"measures": measures, **tone.voice_cues(measures, samples, settings.voice_baseline_samples),
                  "computed_by": "Praat (parselmouth)", "at": datetime.now().astimezone().isoformat(timespec="seconds")}
        if arguments.get("add_to_baseline"):
            result["baseline_samples_now"] = baseline.add(measures)
        if getattr(getattr(app_settings, "personality", None), "person_appraisal", False):   # R15.5 (c)
            from engine.domains.everyday.presence import person_reading     # the voice's cue fused with the text's
            person_reading.voice_heard(user_key(context.user_id), result)
        return ToolResult(_json(result))


AGENT_TOOLS = (PresenceHereNowTool, PresenceDiaryTool, PresenceUnderstandTool, PresenceNudgesTool,
               PresenceEvaluateTool, PresenceConsolidateTool, PresenceDiaryExportTool, PresenceVoiceToneTool)
