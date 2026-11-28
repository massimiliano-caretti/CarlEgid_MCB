"""
The input schemas of the media tools (audio, video, generation, subtitles, speakers, voices, player, image editing)
are their real contract under strict argument validation (docs/TOOL_MODEL.md): calls the tools accept pass, calls
they cannot run are refused with the expected shape, and the action catalogues are consultable.
"""

from __future__ import annotations

import pytest

from engine.tools.framework.arguments import check_arguments
from engine.tools.framework.operations import operation_help, operation_specs
from engine.tools.media.audio import AudioFileTool
from engine.tools.media.generation import (GenerateImageTool, GenerateMusicTool, GenerateVideoTool, TextToAudioTool,
                                           TranscribeAudioTool)
from engine.tools.media.image_edit import EditImageTool, UpscaleImageTool
from engine.tools.media.player import MediaControlTool, PlayMediaTool
from engine.tools.media.speakers import SpeakersTool
from engine.tools.media.subtitles import SubtitlesTool
from engine.tools.media.understanding import AnalyzeVideoTool, SummarizeDocumentTool
from engine.tools.media.video import AddAudioToVideoTool, ExtendVideoTool
from engine.tools.media.vision import AnalyzeImageTool
from engine.tools.media.voice_reply import SpeakRepliesTool
from engine.tools.media.voices import SaveVoiceTool, SpeakWithVoiceTool


def _check(tool, arguments):
    return check_arguments(arguments, tool.definition().input_schema, strict=True, tool=tool)


ACCEPTED = [
    (AudioFileTool, {"action": "info", "path": "song.mp3"}),
    (AudioFileTool, {"action": "edit_tags", "path": "song.mp3", "tags": {"title": "Volare", "year": "1958",
                                                                         "tracknumber": 3, "genre": ""}}),
    (AudioFileTool, {"action": "edit_tags", "path": "song.mp3", "tags": '{"artist": "Modugno"}', "in_place": "true"}),
    (AudioFileTool, {"action": "edit_tags", "path": "song.mp3", "tags": {"artist": ["A", "B"]}, "remove_cover": True}),
    (AudioFileTool, {"action": "convert", "path": "talk.mp4", "format": "MP3", "bitrate_kbps": "320", "start": 12.5,
                     "end": "1:30", "channels": 1, "normalize": True}),
    (AudioFileTool, {"action": "convert", "path": "a.wav", "format": "aac"}),
    (AudioFileTool, {"action": "convert", "path": "a.wav"}),
    (AudioFileTool, {"action": "playlist", "entries": ["a.mp3", {"location": "b.flac", "duration": "3:20"},
                                                       {"location": "https://x.org/c.mp3", "duration": 200}],
                     "format": "pls", "title": "Mix"}),
    (AudioFileTool, {"action": "playlist", "path": "old.m3u", "format": "cue"}),
    (AudioFileTool, {"action": "split_cue", "path": "album.cue", "format": "mp3"}),
    (SubtitlesTool, {"action": "shift", "path": "a.srt", "shift_ms": "-1500", "from": "00:01:00,000"}),
    (SubtitlesTool, {"action": "shift", "path": "a.srt", "shift_ms": 200, "from": 60000}),
    (SubtitlesTool, {"action": "retime", "path": "a.srt", "sync": [["00:00:10,000", 10500], [600000, "00:10:02,000"]]}),
    (SubtitlesTool, {"action": "retime", "path": "a.srt", "sync": [], "from_fps": 25, "to_fps": 23.976}),
    (SubtitlesTool, {"action": "merge", "path": "a.srt", "other_path": "b.srt", "other_offset_ms": 3600000}),
    (SubtitlesTool, {"action": "transcribe", "path": "film.mp4", "language": "auto", "format": "VTT"}),
    (SubtitlesTool, {"action": "validate", "path": "a.vtt"}),
    (SpeakersTool, {"action": "transcribe", "path": "meeting.m4a", "num_speakers": "2", "formats": ["txt", "srt"]}),
    (SpeakersTool, {"action": "anonymize", "path": "m_speakers.json", "extra_names": "Mario Rossi", "formats": "srt",
                    "pseudonyms": {"Anna": "P1"}}),
    (SpeakersTool, {"action": "rename", "path": "m_speakers.json", "names": {"Speaker 1": "Interviewer"}}),
    (SpeakersTool, {"action": "voices"}),
    (SpeakersTool, {"action": "forget_voice", "name": "Anna"}),
    (SpeakersTool, {"action": "enroll", "path": "anna.wav", "name": "Anna", "replace": "false"}),
    (GenerateImageTool, {"prompt": "a red fox", "width": "1024", "height": 576, "seed": 7}),
    (GenerateVideoTool, {"prompt": "waves", "length_frames": 49, "audio": "narration", "narration_text": "Hi",
                         "voice": "paola"}),
    (GenerateVideoTool, {"prompt": "waves", "audio": "None"}),
    (ExtendVideoTool, {"path": "clip.mp4", "prompt": "the camera pans left", "times": "3", "audio": "music",
                       "audio_style": "calm piano"}),
    (ExtendVideoTool, {"path": "clip.mp4", "prompts": "the bird flies away"}),
    (AddAudioToVideoTool, {"path": "clip.mp4", "audio": "ambience", "keep_original_audio": "true"}),
    (GenerateMusicTool, {"style": "italian pop, 110 bpm", "seconds": "90"}),
    (TextToAudioTool, {"text": "Ciao", "format": "ogg", "filename": "greeting"}),
    (TranscribeAudioTool, {"path": "memo.ogg", "language": "auto", "quality": "fast"}),
    (EditImageTool, {"path": "photo.png", "prompt": "sunset sky", "strength": "0.7", "region": [10, 20, 60, 80],
                     "variants": 2}),
    (EditImageTool, {"path": "photo.png", "prompt": "sunset sky", "region": "[10, 20, 60, 80]"}),
    (UpscaleImageTool, {"path": "photo.png"}),
    (PlayMediaTool, {"query": "lofi beats", "source": "video", "queue": False}),
    (PlayMediaTool, {"url": "https://www.youtube.com/watch?v=abc", "title": "Song"}),
    (MediaControlTool, {"action": "seek", "value": 30}),
    (MediaControlTool, {"action": "status"}),
    (SaveVoiceTool, {"name": "my_voice", "sample_path": "me.wav", "consent": True}),
    (SpeakWithVoiceTool, {"text": "Ciao", "voice": "my_voice", "expressiveness": "0.8", "format": "wav"}),
    (SpeakRepliesTool, {"enabled": True, "count": "3"}),
    (AnalyzeImageTool, {"path": "chart.png"}),
    (SummarizeDocumentTool, {"path": "book.pdf", "detail": "Detailed"}),
    (AnalyzeVideoTool, {"path": "clip.mp4", "question": "who speaks?"}),
]


@pytest.mark.parametrize("tool_class, arguments", ACCEPTED)
def test_calls_the_tools_run_pass_strict_validation(tool_class, arguments):
    check = _check(tool_class(), arguments)
    assert not check.violations, (tool_class.name, check.violations)


REFUSED = [
    (AudioFileTool, {"action": "convert"}, "path"),                                 # every action but playlist
    (AudioFileTool, {"action": "convert", "path": "a.wav", "format": "xyz"}, "format"),
    (AudioFileTool, {"action": "playlist", "format": "mp3"}, "format"),              # not a playlist format
    (SubtitlesTool, {"action": "shift", "path": "a.srt"}, "shift_ms"),
    (SubtitlesTool, {"action": "retime", "path": "a.srt", "sync": [[1, 2, 3], [4, 5]]}, "sync"),
    (SpeakersTool, {"action": "forget_voice"}, "name"),
    (SpeakersTool, {"action": "rename", "path": "m_speakers.json"}, "names"),
    (SpeakersTool, {"action": "export", "path": "m_speakers.json", "formats": ["pdf"]}, "formats"),
]


# Values run() clamps, defaults or ignores: the schema leaves them to the code (bitrate 4 on a lossy format is refused
# by ffmpeg.convert's own range check, ignored by the lossless formats).
LEFT_TO_THE_CODE = [
    (AudioFileTool, {"action": "convert", "path": "a.wav", "bitrate_kbps": 4}),
    (AudioFileTool, {"action": "convert", "path": "a.mp3", "format": "flac", "bitrate_kbps": 0, "sample_rate": 0,
                     "channels": 0, "bit_depth": 20}),
    (SubtitlesTool, {"action": "retime", "path": "a.srt", "factor": 0, "sync": [[1000, 1500], [9000, 9800]]}),
    (SubtitlesTool, {"action": "convert", "path": "a.srt", "format": "ass"}),
    (SummarizeDocumentTool, {"path": "a.pdf", "detail": "Detailed"}),
    (SpeakWithVoiceTool, {"text": "Hi", "voice": "me", "format": "ogg"}),
    (PlayMediaTool, {"query": "news", "source": "Podcast"}),
    (AddAudioToVideoTool, {"path": "a.mp4", "audio": "voiceover", "narration_text": "Hi"}),
    (GenerateVideoTool, {"prompt": "waves", "audio": "sfx"}),
]


@pytest.mark.parametrize("tool_class, arguments", LEFT_TO_THE_CODE)
def test_values_the_code_clamps_or_defaults_pass(tool_class, arguments):
    assert not _check(tool_class(), arguments).violations


@pytest.mark.parametrize("tool_class, arguments, field", REFUSED)
def test_calls_the_tools_cannot_run_are_refused_naming_the_field(tool_class, arguments, field):
    check = _check(tool_class(), arguments)
    assert check.violations and any(field in line for line in check.violations), check.violations


@pytest.mark.parametrize("tool_class, actions", [
    (AudioFileTool, ("info", "edit_tags", "waveform", "spectrogram", "convert", "playlist", "split_cue")),
    (SubtitlesTool, ("transcribe", "shift", "retime", "split", "merge", "renumber", "convert", "validate")),
    (SpeakersTool, ("transcribe", "rename", "export", "anonymize", "enroll", "voices", "forget_voice")),
])
def test_action_catalogues_cover_every_action(tool_class, actions):
    tool = tool_class()
    assert tuple(operation_specs(tool)) == actions
    assert tuple(tool.definition().input_schema["properties"]["action"]["enum"]) == actions
    assert "convert" in operation_help(tool) or "voices" in operation_help(tool)
    for action in actions:
        assert operation_help(tool, action).startswith(f"{tool.name} action={action!r}")


def test_declared_defaults_match_what_run_uses():
    from engine.tools.media.audio_schemas import OPERATIONS

    assert OPERATIONS["convert"].args["properties"]["format"]["default"] == "mp3"
    assert OPERATIONS["split_cue"].args["properties"]["format"]["default"] == "flac"
    assert OPERATIONS["playlist"].args["properties"]["format"]["default"] == "m3u8"
    assert EditImageTool.input_schema["properties"]["strength"]["default"] == 0.55
    assert GenerateMusicTool.input_schema["properties"]["seconds"]["default"] == 60
    assert SpeakWithVoiceTool.input_schema["properties"]["expressiveness"]["default"] == 0.5
    assert GenerateVideoTool.input_schema["properties"]["audio"]["default"] == "none"


def test_annotations_state_only_verified_hints():
    assert SaveVoiceTool().definition().annotations.destructive_hint is True        # same name replaced
    assert SpeakersTool().definition().annotations.destructive_hint is True         # forget_voice deletes
    assert PlayMediaTool().definition().annotations.open_world_hint is True         # searches on the internet
    audio = AudioFileTool().definition().annotations
    assert audio.destructive_hint is False and audio.open_world_hint is False
