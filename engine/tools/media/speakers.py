"""
The `speakers` tool: transcripts with speakers (who speaks when), computed OFFLINE on this computer.

Actions:
  transcribe    an audio or video file -> faster-whisper with word times (the same engine as transcribe_audio and
                subtitles) + diarization (engine/assistant/speech/diarization/backends.py: pyannote when installed with its
                pipeline on disk, else sherpa-onnx) -> "Speaker 1 / Speaker 2" with time codes; enrolled voices name
                their speakers (listed in the result); names read in the speech ("thanks Marco") are only SUGGESTED,
                the model asks the user and applies them with `rename` after the OK
  rename        a speaker transcript (.json) + names {"Speaker 1": "Interviewer"} -> new files with the names
  export        a speaker transcript (.json) -> other formats
  anonymize     a speaker transcript (.json) -> real names replaced by pseudonyms (speakers and text) + the map in a
                separate file (keep it apart from the anonymised transcript)
  enroll        a short sample of ONE known voice + a name -> a voiceprint stored locally for this user
  voices        the voices enrolled by this user
  forget_voice  removes one enrolled voice (always confirmed by the user)
Formats: txt, md, json, docx, srt, vtt (names as speaker tags), eaf (ELAN), textgrid (Praat), rttm, qdpx (REFI-QDA),
iramuteq. The speaker transcript .json is always written: it is the input of rename / export / anonymize.

When nothing is installed the tool answers with the exact install commands for this OS and does no work. Files go to
the chat's outputs folder under names that never replace a file. It is keyword-only (engine/agents/tool_choice/tool_selector/):
unrelated turns never see it, so their prompts are byte-identical.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from engine.coding.workspace.paths import resolve_code_path
from engine.core.platform.os_support import write_private_text
from engine.core.i18n import msg
from engine.assistant.speech.diarization import backends, exports
from engine.assistant.speech.diarization.transcript import (SpeakerTranscript, anonymize, apply_voice_matches, assign_speakers,
                                                  match_voices, raw_speaker_map, rename, suggest_names)
from engine.assistant.speech.diarization.voiceprints import FOLDER as VOICE_FOLDER, VoiceError, VoiceprintStore
from engine.assistant.speech.transcription_quality import QUALITY_PARAMETER
from engine.tools.framework.base import Tool, ToolContext, ToolResult, truncate
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import OperationSpec, brief_properties
from engine.tools.media.subtitles import subtitle_limits, unique_output
from engine.core.service_views import MediaBackends, SettingsView

ACTIONS = ("transcribe", "rename", "export", "anonymize", "enroll", "voices", "forget_voice")
# The actions that read no file: every other call (an unknown or missing action included) hands its path to the
# permission checks, so a spelling run() accepts (" Transcribe ") never skips them
PATHLESS_ACTIONS = ("voices", "forget_voice")
DEFAULT_FORMATS = ("txt",)
MAX_PREVIEW_CHARS = 6000
MIN_ENROLL_S = 3.0
MAX_ENROLL_S = 60.0


DESCRIPTION = (
    "Transcript WITH SPEAKERS (who speaks when), offline: faster-whisper + pyannote or sherpa-onnx diarization. "
    "action: transcribe (path = audio / video), rename, export, anonymize (on a _speakers.json), enroll (a sample of "
    "ONE known voice), voices, forget_voice (after the user's confirmation). Arguments: find_tools 'speakers "
    "<action>'. Names heard in the speech are only suggested: rename after the user's OK. New files in the outputs "
    "folder. transcribe may first ask fast or accurate. Plain transcript: transcribe_audio."
)
_NAME_MAP = {"type": "object", "additionalProperties": {"type": "string"}}
_FORMATS = {"type": "array", "items": {"type": "string", "enum": list(exports.FORMATS)},
            "default": list(DEFAULT_FORMATS),
            "description": "Output formats besides the .json: txt md json docx srt vtt eaf (ELAN) textgrid (Praat) "
                           "rttm qdpx (REFI-QDA) iramuteq"}
PROPERTIES = {
    "action": {"type": "string", "enum": list(ACTIONS), "description": "What to do (see the description)"},
    "path": {"type": "string", "description": "Audio / video file (transcribe; over 1 GB: refused), the "
                                              "_speakers.json transcript (rename / export / anonymize) or a voice "
                                              "sample (enroll)"},
    "num_speakers": {"type": "integer", "description": "transcribe: number of speakers when known (omitted or "
                                                       "0: estimated)"},
    "names": {**_NAME_MAP, "description": "transcribe / rename: {\"Speaker 1\": \"Anna\"}, names given or "
                                          "confirmed by the user"},
    "formats": _FORMATS,
    "name": {"type": "string", "description": "enroll / forget_voice: the person's name"},
    "replace": {"type": "boolean", "default": False,
                "description": "enroll: replace a voice already enrolled with that name"},
    "pseudonyms": {**_NAME_MAP, "description": "anonymize: {\"real name\": \"pseudonym\"} (names left out: "
                                               "Person A, Person B...)"},
    "extra_names": {"type": "array", "items": {"type": "string"},
                    "description": "anonymize: other names to hide in the text"},
    "language": {"type": "string", "description": "transcribe: language code, e.g. 'it' ('auto' or omitted: "
                                                  "speech.stt_language when set, else detected)"},
    "quality": {**QUALITY_PARAMETER, "description": "transcribe: " + QUALITY_PARAMETER["description"]},
}
# The model-facing schema: short descriptions; the catalogue keeps the detailed ones (find_tools 'speakers
# <action>'), which validation merges back for the action called
INPUT_SCHEMA = {"type": "object", "required": ["action"], "properties": brief_properties(PROPERTIES, {
    "action": "Action", "path": "Audio / video, _speakers.json or voice sample",
    "num_speakers": "transcribe: if known", "names": "{\"Speaker 1\": \"Anna\"} from the user",
    "formats": "Besides the .json", "name": "Person's name", "replace": "enroll: overwrite",
    "pseudonyms": "anonymize: {real: pseudonym}", "extra_names": "anonymize: names to hide",
    "language": "transcribe: code or auto", "quality": "transcribe: only the user's choice"})}
_P = PROPERTIES


def _spec(summary: str, *names: str, required: tuple[str, ...] = ()) -> OperationSpec:
    """One action's arguments (flat catalogue: first-level properties)."""
    return OperationSpec(summary, {"type": "object", "properties": {name: _P[name] for name in names},
                                   "required": list(required)})


OPERATIONS = {
    "transcribe": _spec("Transcript with speakers of an audio / video file; enrolled voices name their speakers "
                        "(with no diarization engine installed: the install commands, no work)", "path", "num_speakers", "names",
                        "formats", "language", "quality", required=("path",)),
    "rename": _spec("Give names to the speakers of a _speakers.json: new files with the names", "path", "names",
                    "formats", required=("path", "names")),
    "export": _spec("Write a _speakers.json transcript in other formats", "path", "formats", required=("path",)),
    "anonymize": _spec("Anonymised copy (names -> pseudonyms in speakers and text) plus the map in a separate file",
                       "path", "pseudonyms", "extra_names", "formats", required=("path",)),
    "enroll": _spec(f"Store the voiceprint of one person from a sample of them speaking alone ({MIN_ENROLL_S:.0f}-"
                    f"{MAX_ENROLL_S:.0f} s used)", "path", "name", "replace", required=("path", "name")),
    "voices": _spec("List the voices enrolled by this user"),
    "forget_voice": _spec("Delete one enrolled voice (confirmed by the user first)", "name", required=("name",)),
}


def _action(arguments: dict) -> str:
    """The action as run() reads it (spaces and case ignored)."""
    return str(arguments.get("action") or "").strip().lower()


def voice_store(context: ToolContext) -> VoiceprintStore:
    services: SettingsView = context.services
    return VoiceprintStore(services.settings.paths.data_dir / VOICE_FOLDER)


def _formats(arguments: dict) -> list[str]:
    raw = arguments.get("formats")
    if isinstance(raw, str):
        raw = [part for part in raw.replace(",", " ").split()]
    return [str(f).lower() for f in raw] if raw else list(DEFAULT_FORMATS)


def _names(raw) -> dict[str, str]:
    return {str(k): str(v) for k, v in raw.items()} if isinstance(raw, dict) else {}


def _name_list(raw) -> list[str]:
    """extra_names as a list: one name given as a string is one name (comma-separated: several), not its letters."""
    if isinstance(raw, str):
        raw = raw.split(",")
    if not isinstance(raw, (list, tuple)):
        return []
    return [str(name).strip() for name in raw if str(name).strip()]


def speaker_summary(transcript: SpeakerTranscript) -> str:
    lines = []
    for speaker in transcript.speakers:
        spoken = sum(u.end - u.start for u in transcript.utterances if u.speaker == speaker.id)
        how = {"user": "named by the user", "voice": f"enrolled voice, similarity {speaker.voice_score}",
               "pseudonym": "pseudonym"}.get(speaker.name_source, "")
        name = f"{speaker.label} = {speaker.name}" if speaker.name else speaker.label
        lines.append(f"- {name}{f' ({how})' if how else ''}: {exports.clock(spoken)} of speech")
    return "\n".join(lines)


def suggestions_text(transcript: SpeakerTranscript) -> str:
    if not transcript.suggestions:
        return ""
    rows = [f"- {s['label']} may be {s['name']} (at {exports.clock(s['time'])}: \"{s['evidence']}\"; "
            f"{s['votes']} hint{'s' if s['votes'] > 1 else ''})" for s in transcript.suggestions]
    return ("Name suggestions from the context (NOT applied: ask the user to confirm, then call rename with the names "
            "the user approved):\n" + "\n".join(rows))


class SpeakersTool(Tool):
    name = "speakers"
    group = "media"
    path_scope = "file_read"
    description = DESCRIPTION
    input_schema = INPUT_SCHEMA
    operations, operation_key = OPERATIONS, "action"
    annotations = ToolAnnotations(destructive_hint=True, idempotent_hint=False)     # forget_voice deletes a voiceprint

    def target_paths(self, arguments: dict, context: ToolContext) -> list[Path]:
        if _action(arguments) in PATHLESS_ACTIONS:
            return []
        return super().target_paths(arguments, context)

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return _action(arguments) == "forget_voice"

    def permission_summary(self, arguments: dict) -> str:
        action = arguments.get("action", "?")
        if action in ("enroll", "forget_voice"):
            return f"speakers {action}: {arguments.get('name', '')}"
        return f"speakers {action}: {arguments.get('path', '')}"

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        action = _action(arguments)
        if action not in ACTIONS:
            return ToolResult.failure(f"action must be one of {', '.join(ACTIONS)}")
        try:
            if action == "voices":
                return self._voices(context)
            if action == "forget_voice":
                return self._forget(arguments, context)
            path = resolve_code_path(str(arguments.get("path", "")), context)
            if not path.is_file():
                return ToolResult.failure(f"file not found: {path}")
            if action == "transcribe":
                return await self._transcribe(path, arguments, context)
            if action == "enroll":
                return await self._enroll(path, arguments, context)
            return await asyncio.to_thread(self._edit, action, path, arguments, context)
        except (ValueError, backends.DiarizationUnavailable) as exc:
            return ToolResult.failure(str(exc))

    # -- outputs ----------------------------------------------------------------------------------------------------

    def _write(self, transcript: SpeakerTranscript, stem: str, formats: list[str], context: ToolContext,
               media: str = "") -> tuple[list[Path], list[str]]:
        wanted = ["json"] + [f for f in formats if f != "json"]
        services: SettingsView = context.services
        return exports.write(transcript, context.workspace / "outputs", f"{stem}_speakers", wanted, media,
                             subtitle_limits(services.settings))

    def _report(self, head: str, transcript: SpeakerTranscript, files: list[Path], problems: list[str]) -> ToolResult:
        parts = [head, "Speakers:\n" + speaker_summary(transcript)]
        suggestions = suggestions_text(transcript)
        if suggestions:
            parts.append(suggestions)
        parts.append("Files: " + ", ".join(str(f) for f in files))
        if problems:
            parts.append("Not written: " + "; ".join(problems))
        parts.append("Transcript:\n" + truncate(exports.to_txt(transcript), MAX_PREVIEW_CHARS))
        return ToolResult("\n\n".join(parts), files=files)

    # -- transcribe -------------------------------------------------------------------------------------------------

    async def _transcribe(self, path: Path, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.assistant.speech.speech_to_text import decode_audio
        from engine.assistant.speech.transcription_quality import decide_async, status_text, transcribe_kwargs
        from engine.tools.media.generation import MAX_TRANSCRIBE_BYTES

        services: MediaBackends = context.services
        settings = services.settings
        size = path.stat().st_size
        if size > MAX_TRANSCRIBE_BYTES:
            return ToolResult.failure(f"file too large to transcribe ({size // (1024 * 1024)} MB): extract or cut the "
                                      "audio first (e.g. ffmpeg -i video.mp4 -vn -ac 1 -ar 16000 audio.ogg)")
        choice = backends.choose(settings)          # nothing installed: the install commands, before any work
        decision = await decide_async(context, path, arguments.get("quality"))   # review 2026-10-29
        if decision.question is not None:
            return decision.question
        from engine.assistant.speech.model_download import ensure_speech_model

        refusal = await ensure_speech_model(context, decision.quality)    # the one-time download asks first (D80)
        if refusal:
            return ToolResult.failure(refusal)
        stt = services.stt
        await context.status(status_text(path, stt, decision.quality))
        language = arguments.get("language")
        language = None if language in (None, "", "auto") else language
        options = transcribe_kwargs(decision.quality)

        def transcribe():
            data = path.read_bytes()
            if hasattr(stt, "transcribe_words"):
                return data, stt.transcribe_words(data, language, **options)
            return data, stt.transcribe_segments(data, language, **options)

        data, segments = await asyncio.to_thread(transcribe)
        if not segments:
            return ToolResult.failure("no speech recognised in the file")
        await context.status(msg("Recognising the speakers ({engine})", engine=choice.note))
        num_speakers = arguments.get("num_speakers")
        num_speakers = int(num_speakers) if isinstance(num_speakers, (int, float)) and num_speakers > 0 else None

        def diarize():
            samples = decode_audio(data)
            return backends.diarize(samples, settings, num_speakers, with_embeddings=True, choice=choice)

        result = await asyncio.to_thread(diarize)
        transcript = assign_speakers(segments, result.turns, source=path.name, backend=result.backend)
        matched = self._match_enrolled(transcript, result, context)
        unknown = rename(transcript, _names(arguments.get("names")))
        transcript.suggestions = suggest_names(transcript)
        files, problems = await asyncio.to_thread(self._write, transcript, path.stem, _formats(arguments), context,
                                                  str(path))
        model = stt.model_name(decision.quality) if hasattr(stt, "model_name") else ""
        head = (f"Transcript with speakers of {path.name}: {len(transcript.speakers)} speakers, computed offline with "
                f"{choice.note}; speech recognised by faster-whisper{' ' + model if model else ''}.")
        if matched:
            head += "\nNamed by enrolled voices (tell the user, who can correct them): " + ", ".join(
                f"{label} = {name} ({score})" for label, name, score in matched)
        if unknown:
            head += f"\nNames not applied (no such speaker): {', '.join(unknown)}"
        if decision.note:
            head += f"\n({decision.note})"
        return self._report(head, transcript, files, problems)

    def _match_enrolled(self, transcript: SpeakerTranscript, result, context: ToolContext) -> list[tuple[str, str, float]]:
        if not result.centroids or not result.embedding_model:
            return []
        voices = voice_store(context).voices(context.user_id, result.embedding_model)
        if not voices:
            return []
        mapping = raw_speaker_map(transcript, result.turns)
        centroids = {mapping[raw]: vector for raw, vector in result.centroids.items() if raw in mapping}
        services: SettingsView = context.services
        threshold = float(getattr(services.settings.speech, "diarization_match_threshold", 0.5) or 0.5)
        matches = match_voices(centroids, voices, threshold)
        apply_voice_matches(transcript, matches)
        return [(transcript.speaker(sid).label, name, score) for sid, (name, score) in matches.items()]

    # -- rename / export / anonymize ----------------------------------------------------------------------------------

    def _edit(self, action: str, path: Path, arguments: dict, context: ToolContext) -> ToolResult:
        transcript = exports.read(path)
        stem = path.stem[:-len("_speakers")] if path.stem.endswith("_speakers") else path.stem
        if action == "rename":
            names = _names(arguments.get("names"))
            if not names:
                return ToolResult.failure("rename needs names, e.g. {\"Speaker 1\": \"Interviewer\"}")
            unknown = rename(transcript, names)
            if unknown:
                labels = ", ".join(f"{s.label}{' = ' + s.name if s.name else ''}" for s in transcript.speakers)
                return ToolResult.failure(f"no speaker {', '.join(unknown)} in this transcript (speakers: {labels})")
            files, problems = self._write(transcript, f"{stem}_named", _formats(arguments), context)
            return self._report(f"Speakers renamed in {path.name}.", transcript, files, problems)
        if action == "export":
            formats = [f for f in _formats(arguments) if f != "json"] or list(DEFAULT_FORMATS)
            files, problems = exports.write(transcript, context.workspace / "outputs", f"{stem}_speakers", formats,
                                            transcript.source)
            if not files:
                return ToolResult.failure("nothing written: " + "; ".join(problems))
            note = f"\nNot written: {'; '.join(problems)}" if problems else ""
            return ToolResult(f"Exported {path.name}: " + ", ".join(str(f) for f in files) + note, files=files)
        mapping = anonymize(transcript, _names(arguments.get("pseudonyms")), _name_list(arguments.get("extra_names")))
        files, problems = self._write(transcript, f"{stem}_anonymized", _formats(arguments), context)
        key = unique_output(context.workspace / "outputs", f"{stem}_pseudonyms_map", ".json")
        write_private_text(key, json.dumps(mapping, ensure_ascii=False, indent=1))      # real names: owner-only
        result = self._report(f"Anonymised copy of {path.name} (the original is unchanged). The map real name -> "
                              f"pseudonym is in {key}: keep it apart from the anonymised files.",
                              transcript, files, problems)
        result.files.append(key)
        return result

    # -- voices -----------------------------------------------------------------------------------------------------

    async def _enroll(self, path: Path, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.assistant.speech.speech_to_text import SAMPLE_RATE, decode_audio

        name = " ".join(str(arguments.get("name") or "").split())
        if not name:
            return ToolResult.failure("enroll needs the name of the person whose voice is in the sample")
        services: SettingsView = context.services
        embedder = backends.embedder_for(services.settings)

        def embed():
            samples = decode_audio(path.read_bytes())
            seconds = samples.size / SAMPLE_RATE
            if seconds < MIN_ENROLL_S:
                raise ValueError(f"the sample is too short ({seconds:.1f} s): record at least {MIN_ENROLL_S:.0f} s "
                                 "of that person speaking alone (10-30 s is best)")
            samples = samples[:int(MAX_ENROLL_S * SAMPLE_RATE)]
            return embedder.embed(samples), min(seconds, MAX_ENROLL_S)

        vector, seconds = await asyncio.to_thread(embed)
        try:
            voice_store(context).enroll(context.user_id, name, embedder.model_id, vector, seconds,
                                        replace=bool(arguments.get("replace")))
        except VoiceError as exc:
            return ToolResult.failure(str(exc))
        return ToolResult(f"Voice of {name} enrolled from {path.name} ({seconds:.0f} s, model {embedder.model_id}); "
                          "only its embedding is stored on this computer, for this user. Later transcriptions with "
                          "speakers name that voice when it matches.")

    def _voices(self, context: ToolContext) -> ToolResult:
        rows = voice_store(context).listing(context.user_id)
        if not rows:
            return ToolResult("No voice enrolled (action enroll with a short sample of one person speaking alone).")
        return ToolResult("Enrolled voices:\n" + "\n".join(
            f"- {row['name']} ({row['seconds']:.0f} s; {', '.join(row['models'])})" for row in rows))

    def _forget(self, arguments: dict, context: ToolContext) -> ToolResult:
        name = " ".join(str(arguments.get("name") or "").split())
        if not name:
            return ToolResult.failure("forget_voice needs the name of the enrolled voice")
        if not voice_store(context).forget(context.user_id, name):
            return ToolResult.failure(f"no enrolled voice named {name}")
        return ToolResult(f"The enrolled voice of {name} was removed.")
