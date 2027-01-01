"""
The audio summary kind ("Riassunto audio"): a spoken summary of a document, a chat or a set of sources, written by
the model from the sources only and read by CarlEgid's own text-to-speech in ONE neutral narrator voice (no persons,
no names, no dialogue between invented hosts), played in the page with a transcript that lights up as it plays,
chapters, speed control, and an "AI-generated voice" notice that is always shown.

  audiosummary.md    the script (audiosummary_text.parse): '# Title', 'source: ...' lines, '## Chapter' headings,
                     paragraphs. Speaker labels of a dialogue are removed: one narrator reads it
  summary.mp3 / .wav the audio, made by artifact_publish's speech step (engine/tools/artifacts/audio_speak.py), never
                     by the kind (a kind is pure): every sentence spoken in turn, joined, marked as AI-generated in its
                     metadata (engine/storage/ai_mark.py) before it is stored
  audiosummary.json  the step's timing (audiosummary_text.timing): the start and end of every sentence, the waveform,
                     and the script's signature, so the page knows when the audio reads an earlier text
  render             {"index.html": the page, the sources kept}: the transcript, the chapters and the sources are
                     written here, escaped (the page reads without the script); assets/audiosummary.js plays, lights
                     the sentence being read, follows it, seeks by sentence, chapter, waveform or keys, sets the speed
                     (0.75-2x), downloads the subtitles, and starts again where this viewer stopped (the storage
                     capability, declared by the kind, key "audiosummary-position" {sig, at}; the browser's own
                     storage when the page is opened alone)
  EXPORTS            html (the page), md (the script), txt (the transcript), json (script and timing), mp3 / wav (the
                     audio as stored, when there is one), vtt (WebVTT subtitles: one cue a sentence, from the timing,
                     when the audio reads this script)
"""

from __future__ import annotations

import json
from functools import cache
from html import escape

from engine.assistant.artifacts.kinds import kind_code, lenient
from engine.assistant.artifacts.kinds.audiosummary_text import (MAX_CHARS, parse, sentences, signature, timing,
                                                                to_markdown)
from engine.assistant.artifacts.kinds.base import (Export, ExportResult, Files, Kind, Source, asset, kept_sources,
                                                   size_problems, slug, text_export, text_of)
from engine.assistant.artifacts.kinds.page_text import NO_DOWNLOAD, span
from engine.assistant.artifacts.kinds.theme import json_island
from engine.core.i18n import mark

ENTRY = "audiosummary.md"
CAPABILITIES = {"storage": True}                  # where each viewer stopped listening (never asked: CarlEgid's kind)
TIMING = "audiosummary.json"
AUDIO = {"summary.mp3": "audio/mpeg", "summary.wav": "audio/wav"}
SPEEDS = (0.75, 1.0, 1.25, 1.5, 2.0)
_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">{}</svg>'
_LINE = 'fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"'
ICONS = {
    "play": _SVG.format('<path class="as-i-play" d="M8 5.5v13l10.5-6.5z"/>'
                        '<path class="as-i-pause" d="M7 5h3.6v14H7zM13.4 5H17v14h-3.6z"/>'),
    "back": _SVG.format(f'<path d="M12 4.5a7.5 7.5 0 1 1-7.2 9.6" {_LINE}/><path d="M4.5 4.5v5h5" {_LINE}/>'
                        '<text x="12.5" y="15.5">10</text>'),
    "fwd": _SVG.format(f'<path d="M12 4.5a7.5 7.5 0 1 0 7.2 9.6" {_LINE}/><path d="M19.5 4.5v5h-5" {_LINE}/>'
                       '<text x="11.5" y="15.5">10</text>'),
    "download": _SVG.format(f'<path d="M12 4v11m-5-5 5 5 5-5M5 19.5h14" {_LINE}/>'),
    "subtitles": _SVG.format(f'<rect x="3" y="5" width="18" height="14" rx="2.5" {_LINE}/>'
                             f'<path d="M10.5 10.2a2.2 2.2 0 1 0 0 3.6M17 10.2a2.2 2.2 0 1 0 0 3.6" {_LINE}/>'),
}
AI_NOTICE = ("A synthetic voice reads this text, written by CarlEgid from the sources. The audio file is marked as "
             "AI-generated.")
NOT_SPOKEN = "Not spoken yet: ask CarlEgid to read this summary aloud."
STALE = "The text changed after the audio was made: ask CarlEgid to read it again."
LABELS = (
    mark("Audio summary"), mark("AI-generated voice"),
    mark("A synthetic voice reads this text, written by CarlEgid from the sources. The audio file is marked as "
         "AI-generated."),
    mark("Play"), mark("Pause"), mark("Back 10 seconds"), mark("Forward 10 seconds"), mark("Position"),
    mark("{at} of {total}"), mark("Speed"), mark("Chapters"), mark("Transcript"), mark("Sources"),
    mark("Download the audio"), mark("Beginning"), mark("Keys"), mark("play / pause"), mark("back / forward"),
    mark("Not spoken yet: ask CarlEgid to read this summary aloud."),
    mark("The text changed after the audio was made: ask CarlEgid to read it again."),
    mark("The audio could not be loaded."), mark("This summary has no text yet."), NO_DOWNLOAD,
    mark("Download the subtitles (.vtt)"), mark("Continuing from {at}, where you stopped"),
    mark("Start from the beginning"),
)


def read(source: Source) -> tuple[dict, list[str]]:
    text = lenient.strip_fences(text_of(source, ENTRY))
    if ENTRY not in source:
        return parse(""), [f"an audio summary needs {ENTRY}: '# Title', 'source: ...', then '## Chapter' headings "
                           "and the text one narrator reads"]
    data = parse(text)
    spoken = sum(len(sentence) + 1 for sentence in sentences(data))
    if spoken > MAX_CHARS:
        return data, [f"{ENTRY}: {spoken} characters to speak, at most {MAX_CHARS} (about seven minutes): shorten "
                      "the summary"]
    lines = [line for line in text.splitlines() if line.strip() and not line.lstrip().startswith(("#", "<!--"))]
    if not sentences(data) and any(not line.lower().startswith(("source", "fonte", "language")) for line in lines):
        return data, [f"{ENTRY}: no text to read found (write paragraphs under '## Chapter' headings)"]
    return data, []


def recording(source: Source, data: dict) -> tuple[dict | None, str, str]:
    """(the timing, the audio's path, its state): "synced", "stale" (an earlier script) or "none" (no audio)."""
    found = None
    if TIMING in source:
        value, problems = lenient.loads(text_of(source, TIMING), TIMING)
        found = None if problems else timing(value)
    audio = found["audio"] if found and found["audio"] in source and found["audio"] in AUDIO else ""
    if not found or not audio:
        return None, "", "none"
    if found["sig"] != signature(data) or len(found["cues"]) != len(sentences(data)):
        return found, audio, "stale"
    return found, audio, "synced"


def _clock(seconds: float) -> str:
    whole = int(round(seconds))
    return f"{whole // 3600}:{whole % 3600 // 60:02d}:{whole % 60:02d}" if whole >= 3600 else f"{whole // 60}:{whole % 60:02d}"


def _wave(peaks: list[float]) -> str:
    bars = "".join(f'<rect x="{index + 0.15:.2f}" y="{20 - max(1.0, value * 19):.2f}" width="0.7" '
                   f'height="{max(2.0, value * 38):.2f}" rx="0.35"/>' for index, value in enumerate(peaks))
    return (f'<svg class="as-bars" viewBox="0 0 {max(1, len(peaks))} 40" preserveAspectRatio="none" aria-hidden="true">'
            f"{bars}</svg>")


def _player(found: dict, audio: str, state: str, starts: list[float]) -> str:
    total = found["duration"] or (found["cues"][-1][1] if found["cues"] else 0)
    ticks = "".join(f'<span class="as-tick" style="left:{start / total * 100:.3f}%"></span>'
                    for start in starts[1:] if total)
    speeds = "".join(f'<option value="{speed}"{" selected" if speed == 1.0 else ""}>{speed:g}×</option>'
                     for speed in SPEEDS)
    button = '<button type="button" class="as-{0}" data-t-label="{1}" data-t-title="{1}" aria-label="{1}" title="{1}">{2}</button>'
    stale = f'<p class="as-note as-stale">{span(STALE)}</p>' if state == "stale" else ""
    return (f'<section class="as-player" data-state="{state}">{stale}'
            f'<audio class="as-audio" src="{escape(audio)}" preload="metadata"></audio>'
            f'<div class="as-row">{button.format("play", "Play", ICONS["play"])}'
            f'{button.format("back", "Back 10 seconds", ICONS["back"])}'
            f'{button.format("fwd", "Forward 10 seconds", ICONS["fwd"])}'
            f'<div class="as-wave" role="slider" tabindex="0" data-t-label="Position" aria-label="Position" '
            f'aria-valuemin="0" aria-valuemax="{round(total)}" aria-valuenow="0" aria-valuetext="0:00">'
            f'{_wave(found["peaks"])}<div class="as-done" aria-hidden="true">{_wave(found["peaks"])}</div>{ticks}'
            f'<span class="as-head" aria-hidden="true"></span></div>'
            f'<span class="as-time"><span class="as-now">0:00</span> / {_clock(total)}</span>'
            f'<label class="as-speed"><span>{span("Speed")}</span>'
            f'<select data-t-label="Speed" aria-label="Speed">{speeds}</select></label>'
            f'<a class="as-dl" href="{escape(audio)}?download=1" download="{escape(audio)}" data-t-title="Download the audio" '
            f'title="Download the audio" aria-label="Download the audio" data-t-label="Download the audio">'
            f'{ICONS["download"]}</a>'
            + (button.format("vtt", "Download the subtitles (.vtt)", ICONS["subtitles"]) if state == "synced" else "")
            + f'</div><p class="as-note as-resume" role="status" hidden><span class="as-resume-text"></span> '
            f'<button type="button" class="as-restart">{span("Start from the beginning")}</button></p>'
            f'<p class="as-note as-error" hidden>{span("The audio could not be loaded.")}</p>'
            f'<p class="as-note as-nodl" role="status" hidden>{span(NO_DOWNLOAD)}</p></section>')


def render_page(source: Source, title: str = "", shared: bool = False) -> str:
    """The page; `shared`: its code as the kind's shared files (page_code(), kind_code.py), else inline (the
    export)."""
    data = read(source)[0]
    name = data["title"] or title.strip() or "Audio summary"
    found, audio, state = recording(source, data)
    cues = found["cues"] if found and state == "synced" else []
    starts, index, chapters, text = [], 0, [], []
    for number, chapter in enumerate(data["chapters"]):
        start = cues[index][0] if cues else 0.0
        starts.append(start)
        label = escape(chapter["title"]) if chapter["title"] else span("Beginning")
        time = f'<span class="as-at">{_clock(start)}</span>' if cues else ""
        chapters.append(f'<li><button type="button" class="as-chap" data-c="{number}" data-i="{index}">'
                        f'<span class="as-ct">{label}</span>{time}</button></li>')
        heading = f'<h2 id="as-c{number}">{escape(chapter["title"])}</h2>' if chapter["title"] else ""
        paragraphs, at = [], 0
        for size in chapter["paragraphs"]:
            spans = " ".join(f'<span class="as-s" data-i="{index + at + offset}">{escape(sentence)}</span>'
                             for offset, sentence in enumerate(chapter["sentences"][at:at + size]))
            paragraphs.append(f"<p>{spans}</p>")
            at += size
        text.append(f'<section class="as-chapter">{heading}{"".join(paragraphs)}</section>')
        index += len(chapter["sentences"])
    notice = (f'<p class="as-ai" role="note"><span class="as-ai-icon" aria-hidden="true">AI</span>'
              f'<span><strong>{span("AI-generated voice")}</strong> {span(AI_NOTICE)}</span></p>')
    player = _player(found, audio, state, starts) if found and audio else f'<p class="as-note">{span(NOT_SPOKEN)}</p>'
    toc = (f'<nav class="as-toc" data-t-label="Chapters" aria-label="Chapters"><h2>{span("Chapters")}</h2>'
           f'<ol>{"".join(chapters)}</ol></nav>') if len(chapters) > 1 else ""
    sources = "".join(f"<li>{_source(item)}</li>" for item in data["sources"])
    empty = "" if text else f'<p class="as-note">{span("This summary has no text yet.")}</p>'
    keys = (f'<p class="as-keys" aria-hidden="true" hidden>{span("Keys")}: <kbd>Space</kbd> {span("play / pause")} · '
            f'<kbd>←</kbd><kbd>→</kbd> {span("back / forward")}</p>')
    payload = json.dumps({"title": name, "cues": cues, "starts": starts, "sig": signature(data)}, separators=(",", ":"))
    body = (f'<div class="as" data-state="{state}"><header class="as-top"><p class="as-kind">{span("Audio summary")}</p>'
            f'<h1>{escape(name)}</h1>{notice}</header>{player}<div class="as-body">{toc}'
            f'<article class="as-text" data-t-label="Transcript" aria-label="Transcript">{"".join(text)}{empty}</article>'
            f'</div><footer class="as-foot">'
            + (f'<h2>{span("Sources")}</h2><ul class="as-sources">{sources}</ul>' if sources else "")
            + f'{keys}<p class="as-live" aria-live="polite"></p></footer></div>'
            f'<script type="application/json" id="as-data">'
            f'{json_island(payload)}</script>')
    return kind_code.page(page_code(), name, body, standalone=not shared)


@cache
def page_code() -> kind_code.Code:
    """The page-independent part of every audio summary page (kind_code.py): its scripts and labels and its style
    sheet; the same bytes for every summary."""
    return kind_code.build("audiosummary", asset("applice_kit.js") + "\n" + asset("audiosummary.js"),
                           asset("audiosummary.css"), LABELS, common=False)


def _source(text: str) -> str:
    """A source as a link when it is an address, else as written."""
    if text.startswith(("http://", "https://")) and " " not in text:
        return f'<a href="{escape(text)}" rel="noopener noreferrer" target="_blank">{escape(text)}</a>'
    return escape(text)


# ----- the kind ----------------------------------------------------------------------------------------------------

def render(source: Source, title: str = "") -> Files:
    files: dict = kept_sources(source)
    files.update(kind_code.files(page_code()))
    files["index.html"] = render_page(source, title, shared=True).encode("utf-8")
    return files


def validate(source: Source) -> list[str]:
    return size_problems(source) + read(source)[1]


def blank(title: str = "", language: str = "") -> dict[str, str]:
    return {ENTRY: f"# {title or 'Audio summary'}\nsource: \n\n## \n"}


def transcript(source: Source) -> str:
    data = read(source)[0]
    parts = [data["title"]] if data["title"] else []
    for chapter in data["chapters"]:
        parts += ([chapter["title"]] if chapter["title"] else []) + [" ".join(chapter["sentences"])]
    return "\n\n".join(parts) + "\n"


def _audio_export(path: str) -> Export:
    def run(source: Source, title: str) -> ExportResult:
        value = source.get(path)
        if not isinstance(value, bytes):
            return ExportResult(False, message="this summary has no audio of that format: ask CarlEgid to read it aloud")
        return ExportResult(True, f"{slug(title or 'audio_summary')}{path[path.rindex('.'):]}", AUDIO[path], value)
    return Export(path.rsplit(".", 1)[1], AUDIO[path], run)


def _stamp(seconds: float) -> str:
    whole = int(seconds)
    millis = int(round((seconds - whole) * 1000))
    if millis == 1000:
        whole, millis = whole + 1, 0
    return f"{whole // 3600:02d}:{whole % 3600 // 60:02d}:{whole % 60:02d}.{millis:03d}"


def subtitles(source: Source) -> str | None:
    """WebVTT of the summary: one cue a sentence at the times the audio reads it; None when no audio reads this
    script (none, or an earlier one)."""
    data = read(source)[0]
    found, _, state = recording(source, data)
    if state != "synced":
        return None
    lines = ["WEBVTT", ""]
    for number, (sentence, (start, end)) in enumerate(zip(sentences(data), found["cues"]), 1):
        text = sentence.replace("-->", "→").replace("\n", " ").strip()
        lines += [str(number), f"{_stamp(start)} --> {_stamp(max(end, start + 0.001))}", text, ""]
    return "\n".join(lines)


def _vtt(source: Source, title: str) -> ExportResult:
    text = subtitles(source)
    if text is None:
        return ExportResult(False, message="no audio reads this summary yet: ask CarlEgid to read it aloud")
    return ExportResult(True, f"{slug(title or 'audio_summary')}.vtt", "text/vtt; charset=utf-8", text.encode("utf-8"))


def _json(source: Source, title: str) -> bytes:
    data = read(source)[0]
    found = recording(source, data)[0]
    return json.dumps({**data, "timing": found}, ensure_ascii=False, indent=1).encode("utf-8")


EXPORTS = {
    "html": text_export("html", "text/html; charset=utf-8",
                        lambda source, title: render_page(source, title).encode("utf-8")),
    "md": text_export("md", "text/markdown; charset=utf-8",
                      lambda source, title: to_markdown(read(source)[0]).encode("utf-8")),
    "txt": text_export("txt", "text/plain; charset=utf-8", lambda source, title: transcript(source).encode("utf-8")),
    "json": text_export("json", "application/json", _json),
    "mp3": _audio_export("summary.mp3"),
    "wav": _audio_export("summary.wav"),
    "vtt": Export("vtt", "text/vtt; charset=utf-8", _vtt),
}

KIND = Kind("audiosummary", ENTRY, render, validate, EXPORTS,
            "an audio summary: a script written from the sources, read by CarlEgid's text-to-speech in one neutral "
            "voice (marked as AI-generated), with a transcript that follows the voice, chapters and speed "
            "(audiosummary.md)", blank=blank, capabilities=CAPABILITIES)
