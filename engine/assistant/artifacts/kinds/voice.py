"""
The voice kind ("Voce"): a text-to-speech studio page. The text is read aloud with one of CarlEgid's voices (Piper,
Kokoro, the owner's cloned voices) through the `speech` capability (engine/assistant/artifacts/runtime/speech.py),
which the kind declares by itself (CAPABILITIES): a voice artifact always has it.

  voice.json   {"text": the script, "voice": a voice id ("kokoro:if_sara") or a bare name ("sara"),
                "settings": {"speed" 0.5-2, "pitch" 0.7-1.4, "exaggeration" 0-1, "cfg" 0-1, "language", "format",
                             "engine" (a saved voice: "qwen3tts" | "chatterbox" | "whisperspeech" | "whisperspeech_medium" | "")},
                "history": [{"id", "text", "voice", "asset_id", "format", "duration", "peaks" (one character a bar,
                0-9a-z), "created", "settings", "paragraphs": [[start_s, end_s]] of each paragraph in the audio}],
                "pronunciation": [{"word", "say", "whole_word", "match_case", "on"}] (this AppliCE's own list, the
                format of CarlEgid's pronunciation dictionary without phonemes, languages or regular expressions:
                applied before the voice reads, runtime/speech.py; edited in the page, assets/voice_words.js)}
  pauses       '[pause 1s]', '[pause 500ms]', '[pause]' in the text: silence where it stands (runtime/speech_audio.py
               marked_pieces), never read aloud; the page's Short pause / Long pause buttons write them
  simple       script.txt (or voice.txt / voice.md, or plain text written into voice.json): the text to read, with
               optional first lines "voice: sara", "speed: 1.1", "language: it", "format: mp3" (also in Italian:
               voce, velocità, lingua, formato); a fenced or slightly broken voice.json is repaired, never refused
  render       {"index.html": the studio (assets/voice.js, voice.css, office.js / office.css), voice.json (cleaned;
                a script.txt it was made from is removed: None)}; "Regenerate this paragraph" (assets/voice_paragraph.js)
                says again the paragraph the cursor is in and splices it into the newest audio (runtime/speech.py),
                when that audio was made from as many paragraphs as the text has
  EXPORTS      txt (the script), json (voice.json), html (the page), wav / mp3 (the newest generation's audio:
               rendering.export_assets hands its file from the asset store as "_assets/<id>"; converted with ffmpeg
               when it was made in the other format)
  blank(title) an empty studio with DEFAULT_VOICE (an Italian Kokoro voice)
The audio itself lives in the artifact's asset store (the page plays it from there): a version holds only the script,
the choices and the history's references.
"""

from __future__ import annotations

import json
import math
import re
from html import escape

from engine.assistant.artifacts.kinds import lenient
from engine.assistant.artifacts.kinds.base import Export, ExportResult, Files, Kind, Source, asset, kept_sources, \
    size_problems, slug, text_export, text_of
from engine.assistant.artifacts.kinds.office_icons import button
from engine.assistant.artifacts.kinds.page_text import island
from engine.assistant.artifacts.kinds.theme import json_island, page
from engine.core.i18n import mark

ENTRY = "voice.json"
SIMPLE = ("script.txt", "voice.txt", "voice.md")
CAPABILITIES = {"speech": True}
DEFAULT_VOICE = "kokoro:if_sara"
MAX_TEXT = 100_000
MAX_HISTORY = 200
MAX_PEAKS = 400
MAX_PARAGRAPHS = 2000
MAX_WORDS = 500                       # the pronunciation list (runtime/speech.py MAX_WORDS)
WORD_KEYS = ("word", "say", "whole_word", "match_case", "on")
PEAK_DIGITS = "0123456789abcdefghijklmnopqrstuvwxyz"
FORMATS = ("wav", "mp3")
CLONE_ENGINES = ("qwen3tts", "chatterbox", "whisperspeech", "whisperspeech_medium")   # clone_engines.ENGINES
RANGES = {"speed": (0.5, 2.0, 1.0), "pitch": (0.7, 1.4, 1.0), "exaggeration": (0.0, 1.0, 0.5), "cfg": (0.0, 1.0, 0.5)}
HEADER_KEYS = {"voice": "voice", "voce": "voice", "speed": "speed", "velocità": "speed", "velocita": "speed",
               "language": "language", "lingua": "language", "format": "format", "formato": "format",
               "pitch": "pitch", "tono": "pitch"}
_HEADER = re.compile(r"^\s*([A-Za-zà]+)\s*[:=]\s*(.+?)\s*$")
_ID = re.compile(r"[^\w:.-]")
LABELS = (
    mark("Voice"), mark("Voices"), mark("Text to read"), mark("Write or paste the text to read aloud…"),
    mark("{count} / {limit} characters"), mark("{count} characters"), mark("Generate"), mark("Generating…"),
    mark("Waiting: {count} ahead in the queue"), mark("Sentence {done} of {total}"), mark("Ready in {seconds} s"),
    mark("Play"), mark("Pause"), mark("Download WAV"), mark("Download MP3"), mark("History"),
    mark("No generations yet: write a text and press Generate."), mark("Use these settings"), mark("Delete"),
    mark("Delete this generation?"), mark("Delete the voice {name}? It goes to the trash of your voices."),
    mark("Yes, delete"), mark("Cancel"), mark("Search voices"), mark("All languages"), mark("All engines"),
    mark("Any gender"), mark("Female"), mark("Male"), mark("Listen"), mark("Selected"), mark("Settings"),
    mark("Speed"), mark("Pitch"), mark("Expressiveness"), mark("Guidance (CFG)"), mark("Language"), mark("Format"),
    mark("Reset"), mark("Clone a voice"), mark("My voices"), mark("Record"), mark("Upload a file"),
    mark("Voice name"), mark("Create voice"), mark("Creating the voice…"), mark("Voice {name} created"),
    mark("I have the right to use this voice: it is mine or the person has given consent"),
    mark("Cloned voices carry an inaudible audio watermark"),
    mark("A clean sample of 5 to 60 seconds: one person speaking, no music."),
    mark("Sample: {seconds} s"), mark("Open this AppliCE in CarlEgid to generate audio."),
    mark("The owner has not allowed generating audio from a shared link."),
    mark("People who open the shared link may generate audio (never with your voices)"),
    mark("Only in this session: the owner keeps the history"), mark("No voice matches"),
    mark("No voices of your own yet: record or upload a file to clone one."), mark("No voices available yet."),
    mark("Choose a voice"), mark("Saved voice"), mark("Multilingual"), mark("Italian"), mark("English"),
    mark("Spanish"), mark("French"), mark("German"), mark("Portuguese"), mark("Japanese"), mark("Chinese"),
    mark("Hindi"), mark("Not generated: {reason}"), mark("Voice studio"), mark("Close"), mark("Beta"),
    mark("Engine"), mark("The voice's own"), mark("experimental"), mark("{engine} is not available: {reason}"),
    mark("its environment is not installed"), mark("its helper is missing"), mark("its models are not downloaded"),
    mark("Chatterbox marks its audio with an inaudible watermark; the other engines do not"), mark("default"),
    mark("Best Italian speaker similarity of these engines in its published report; Apache-2.0, no watermark"),
    mark("Its audio carries an inaudible watermark (always on)"), mark("Experimental: best in English"),
    mark("Experimental: best in English; larger and slower than the small one"),
    mark("Your recordings and samples"), mark("Other file from the computer…"), mark("Recording"),
    mark("Sample of {name}"), mark("No recordings yet: press Record, or choose a file from the computer."),
    mark("Loading…"),
    # neutral voice labels (assets/voice_labels.js): "Italian · female 1", never a person's name
    mark("Regenerate this paragraph"),
    mark("Say again only the paragraph the cursor is in, keeping the rest of the audio"),
    mark("Paragraph {n} said again"), mark("female {n}"), mark("male {n}"), mark("voice {n}"),
    # pauses and the pronunciation list (assets/voice_words.js)
    mark("Short pause"), mark("Long pause"), mark("Insert a pause where the cursor is: the voice stays silent there"),
    mark("How to say it"), mark("Words this voice studio says in its own way, before the voice reads the text"),
    mark("Written as"), mark("Say it as"), mark("Whole words only"), mark("Same capitals"),
    mark("Add a pronunciation"), mark("Remove this pronunciation"), mark("Used: off, the line is kept"),
    mark("No pronunciations yet: add a word, an acronym or a place name and how to say it."),
)


def _number(value, low: float, high: float, fallback: float) -> float:
    try:
        number = float(value.strip().replace(",", ".") if isinstance(value, str) else value)
    except (TypeError, ValueError):
        return fallback
    return round(min(max(number, low), high), 3) if math.isfinite(number) else fallback


def _clean_voice(value) -> str:
    return _ID.sub("", str(value or "").strip())[:80]


def clean_settings(value) -> dict:
    value = value if isinstance(value, dict) else {}
    settings = {key: _number(value.get(key), low, high, default) for key, (low, high, default) in RANGES.items()}
    settings["language"] = re.sub(r"[^a-zA-Z-]", "", str(value.get("language") or ""))[:8].lower()
    settings["format"] = value.get("format") if value.get("format") in FORMATS else "wav"
    settings["engine"] = value.get("engine") if value.get("engine") in CLONE_ENGINES else ""
    return settings


def pack_peaks(peaks) -> str:
    """The waveform as one character per bar, 0-9a-z = loudness 0..35 (short: the chat reads voice.json too)."""
    if isinstance(peaks, str):
        return re.sub(r"[^0-9a-z]", "", peaks.lower())[:MAX_PEAKS]
    if not isinstance(peaks, list):
        return ""
    return "".join(PEAK_DIGITS[round(_number(value, 0, 1, 0) * 35)] for value in peaks[:MAX_PEAKS])


def _clean_entry(item, index: int) -> dict | None:
    if not isinstance(item, dict):
        return None
    asset_id = re.sub(r"[^A-Za-z0-9_-]", "", str(item.get("asset_id") or ""))[:64]
    if not asset_id:
        return None
    peaks = item.get("peaks")
    return {"id": re.sub(r"[^\w-]", "", str(item.get("id") or ""))[:40] or f"g{index + 1}",
            "text": str(item.get("text") or "")[:MAX_TEXT], "voice": _clean_voice(item.get("voice")),
            "asset_id": asset_id, "format": item.get("format") if item.get("format") in FORMATS else "wav",
            "duration": _number(item.get("duration"), 0, 86_400, 0),
            "peaks": pack_peaks(peaks),
            "created": str(item.get("created") or "")[:40], "settings": clean_settings(item.get("settings")),
            "paragraphs": _spans(item.get("paragraphs"))}


def _spans(value) -> list[list[float]]:
    """[[start, end]] seconds, in order and not overlapping; [] when they are not."""
    try:
        spans = [[round(float(start), 3), round(float(end), 3)] for start, end in (value or [])[:MAX_PARAGRAPHS]]
    except (TypeError, ValueError):
        return []
    ordered = all(0 <= start < end <= 86_400 for start, end in spans) and all(
        spans[at][1] <= spans[at + 1][0] for at in range(len(spans) - 1))
    return spans if ordered else []


def clean_words(value) -> list[dict]:
    """The pronunciation list as it is kept: complete entries only (a word and how to say it), checked as CarlEgid's
    dictionary checks a user's own (engine/assistant/speech/pronunciation_entries.py), without regular expressions."""
    from engine.assistant.speech.pronunciation_entries import clean_entries
    if not isinstance(value, list):
        return []
    kept = clean_entries([item for item in value[:MAX_WORDS] if isinstance(item, dict) and not item.get("regex")],
                         regex_allowed=False, strict=False, limit=MAX_WORDS)
    return [{key: entry[key] for key in WORD_KEYS} for entry in kept]


def normalize(value) -> dict:
    value = value if isinstance(value, dict) else {}
    history = value.get("history") if isinstance(value.get("history"), list) else []
    return {"text": str(value.get("text") or "")[:MAX_TEXT], "voice": _clean_voice(value.get("voice")) or DEFAULT_VOICE,
            "settings": clean_settings(value.get("settings")),
            "history": [entry for index, item in enumerate(history[:MAX_HISTORY]) if (entry := _clean_entry(item, index))],
            "pronunciation": clean_words(value.get("pronunciation"))}


def from_script(text: str) -> dict:
    """A plain script: header lines (voice: sara, speed: 1.1...) at the top, then the text (paragraphs kept)."""
    lines = lenient.strip_fences(text or "").replace("\r\n", "\n").split("\n")
    found: dict = {"settings": {}}
    index = 0
    while index < len(lines):
        line = lines[index]
        match = _HEADER.match(line)
        key = HEADER_KEYS.get(match.group(1).lower()) if match else None
        if not line.strip() and index == 0:
            index += 1
            continue
        if key is None:
            break
        if key == "voice":
            found["voice"] = match.group(2)
        else:
            found["settings"][key] = match.group(2)
        index += 1
    found["text"] = "\n".join(lines[index:]).strip("\n")
    return normalize(found)


def read(source: Source) -> tuple[dict, list[str], list[str]]:
    """(the studio's data, the simple files it was made from, problems that stop it)."""
    simple = next((path for path in SIMPLE if path in source), None)
    if simple:
        return from_script(text_of(source, simple)), [simple], []
    if ENTRY not in source:
        return normalize({}), [], [f"a voice artifact needs {ENTRY} or script.txt (the text to read, first line "
                                   "'voice: sara')"]
    text = text_of(source, ENTRY)
    if text.strip() and not lenient.looks_like_json(text):
        return from_script(text), [], []
    value, problems = lenient.loads(text or "{}", ENTRY)
    if problems and text.strip():
        return from_script(text), [], []                 # broken JSON: read as a script, never refused
    return normalize(value), [], []


def load(source: Source) -> dict:
    return read(source)[0]


# ----- the page -----------------------------------------------------------------------------------------------------

def _range(name: str, label: str, step: str) -> str:
    low, high, default = RANGES[name]
    return (f'<label class="vs-slider" data-setting="{name}"><span class="vs-slider-head"><span data-t="{label}">'
            f'{label}</span><output data-out="{name}">{default}</output></span>'
            f'<input type="range" min="{low}" max="{high}" step="{step}" value="{default}" data-input="{name}" '
            f'aria-label="{label}" data-t-label="{label}"></label>')


def _sidebar() -> str:
    return (
        '<aside class="vs-side" aria-label="Voice" data-t-label="Voice">'
        '<section class="vs-card"><h2 data-t="Voice">Voice</h2>'
        '<button type="button" class="vs-current" data-act="picker" aria-expanded="false"></button>'
        '<div class="vs-picker" hidden><div class="vs-filters">'
        '<input type="search" class="vs-search" data-t-label="Search voices" aria-label="Search voices">'
        '<select data-filter="language" aria-label="Language" data-t-label="Language"></select>'
        '<select data-filter="engine" aria-label="All engines" data-t-label="All engines"></select>'
        '<select data-filter="gender" aria-label="Any gender" data-t-label="Any gender"></select></div>'
        '<ul class="vs-voices" role="listbox" aria-label="Voices" data-t-label="Voices"></ul></div></section>'
        '<section class="vs-card"><div class="vs-card-head"><h2 data-t="Settings">Settings</h2>'
        '<button type="button" class="vs-link" data-act="reset" data-t="Reset">Reset</button></div>'
        + _range("speed", "Speed", "0.05") + _range("pitch", "Pitch", "0.01")
        + _range("exaggeration", "Expressiveness", "0.05") + _range("cfg", "Guidance (CFG)", "0.05")
        + '<div class="vs-row"><label class="vs-field" data-setting="language"><span data-t="Language">Language</span>'
        '<select data-input="language"></select></label>'
        '<label class="vs-field"><span data-t="Format">Format</span><select data-input="format">'
        '<option value="wav">WAV</option><option value="mp3">MP3</option></select></label></div>'
        '<label class="vs-field" data-setting="engine"><span data-t="Engine">Engine</span>'
        '<select data-input="engine"></select></label></section>'
        '<section class="vs-card vs-clone" hidden><div class="vs-card-head"><h2 data-t="My voices">My voices</h2>'
        '<button type="button" class="vs-link" data-act="clone-open" data-t="Clone a voice">Clone a voice</button>'
        '</div><ul class="vs-mine"></ul><div class="vs-clone-form" hidden>'
        '<p class="vs-note" data-t="A clean sample of 5 to 60 seconds: one person speaking, no music.">'
        'A clean sample of 5 to 60 seconds: one person speaking, no music.</p>'
        '<div class="vs-row"><button type="button" data-act="record" data-t="Record">Record</button>'
        '<button type="button" class="vs-upload" data-act="upload" data-t="Upload a file">Upload a file</button>'
        '<input type="file" accept="audio/*" data-input="sample" hidden></div>'
        '<div class="vs-samples" hidden></div>'
        '<audio class="vs-sample" controls hidden></audio><p class="vs-sample-info vs-note"></p>'
        '<label class="vs-field"><span data-t="Voice name">Voice name</span>'
        '<input type="text" maxlength="40" data-input="clone-name" autocomplete="off"></label>'
        '<label class="vs-field"><span data-t="Engine">Engine</span><select data-input="clone-engine"></select>'
        '</label><p class="vs-note vs-engine-about" hidden></p><p class="vs-note vs-engine-note" hidden></p>'
        '<label class="vs-consent"><input type="checkbox" data-input="consent"> <span data-t="I have the right to use '
        'this voice: it is mine or the person has given consent">I have the right to use this voice: it is mine or '
        'the person has given consent</span></label>'
        '<p class="vs-note vs-mark" data-t="Chatterbox marks its audio with an inaudible watermark; the other engines '
        'do not">Chatterbox marks its audio with an inaudible watermark; the other engines do not</p>'
        '<div class="vs-row"><button type="button" data-act="clone-cancel" data-t="Cancel">Cancel</button>'
        '<button type="button" class="primary" data-act="clone-create" disabled data-t="Create voice">Create voice'
        '</button></div><p class="vs-clone-status vs-note" aria-live="polite"></p></div></section>'
        '<section class="vs-card vs-words"><div class="vs-card-head"><h2 data-t="How to say it">How to say it</h2>'
        '<button type="button" class="vs-link" data-act="word-add" data-t="Add a pronunciation">Add a pronunciation'
        '</button></div><p class="vs-note" data-t="Words this voice studio says in its own way, before the voice reads '
        'the text">Words this voice studio says in its own way, before the voice reads the text</p>'
        '<ul class="vs-word-list"></ul><p class="vs-note vs-words-empty" data-t="No pronunciations yet: add a word, an '
        'acronym or a place name and how to say it.">No pronunciations yet: add a word, an acronym or a place name and '
        'how to say it.</p></section>'
        '<section class="vs-card vs-share" hidden><label class="vs-consent"><input type="checkbox" '
        'data-input="share"> <span data-t="People who open the shared link may generate audio (never with your '
        'voices)">People who open the shared link may generate audio (never with your voices)</span></label>'
        '</section></aside>')


def _main(data: dict) -> str:
    return (
        '<main class="vs-main"><section class="vs-editor">'
        f'<label class="visually-hidden" for="vs-text" data-t="Text to read">Text to read</label>'
        f'<textarea id="vs-text" class="vs-text" spellcheck="true" data-t-placeholder="Write or paste the text to read '
        f'aloud…">{escape(data["text"])}</textarea>'
        '<div class="vs-pauses">'
        '<button type="button" class="vs-pause" data-act="pause-short" data-pause="0.5s" data-t="Short pause" '
        'data-t-title="Insert a pause where the cursor is: the voice stays silent there" title="Insert a pause where the '
        'cursor is: the voice stays silent there">Short pause</button>'
        '<button type="button" class="vs-pause" data-act="pause-long" data-pause="1.5s" data-t="Long pause" '
        'data-t-title="Insert a pause where the cursor is: the voice stays silent there" title="Insert a pause where the '
        'cursor is: the voice stays silent there">Long pause</button></div>'
        '<div class="vs-editor-foot"><span class="vs-count"></span><span class="vs-notice" aria-live="polite"></span>'
        '<button type="button" class="vs-redo" data-act="redo" data-t="Regenerate this paragraph" disabled '
        'data-t-title="Say again only the paragraph the cursor is in, keeping the rest of the audio" '
        'title="Say again only the paragraph the cursor is in, keeping the rest of the audio">Regenerate this '
        'paragraph</button>'
        '<button type="button" class="primary vs-generate" data-act="generate" data-t="Generate">Generate</button></div>'
        '<div class="vs-progress" hidden><div class="vs-progress-bar"><span></span></div>'
        '<span class="vs-progress-text" aria-live="polite"></span></div></section>'
        '<section class="vs-player" hidden><button type="button" class="vs-play" data-act="play" data-t-label="Play" '
        'aria-label="Play"></button><div class="vs-wave-wrap"><canvas class="vs-wave" height="64"></canvas>'
        '<div class="vs-times"><span class="vs-time">0:00</span><span class="vs-length">0:00</span></div></div>'
        '<div class="vs-downloads"><button type="button" data-act="download-wav" data-t="Download WAV">Download WAV'
        '</button><button type="button" data-act="download-mp3" data-t="Download MP3">Download MP3</button></div>'
        '<audio class="vs-audio" preload="auto"></audio></section>'
        '<section class="vs-history"><h2 data-t="History">History</h2><ul class="vs-history-list"></ul>'
        '<p class="vs-empty vs-note" data-t="No generations yet: write a text and press Generate.">No generations '
        'yet: write a text and press Generate.</p></section></main>')


def render_page(source: Source, title: str = "") -> str:
    data = load(source)
    name = title.strip() or "Voice studio"
    bar = ('<div class="office-bar vs-bar" role="toolbar" aria-label="Voice studio" data-t-label="Voice studio">'
           f'<span class="vs-title">{escape(name)}</span><span class="vs-badge" data-t="Beta">Beta</span>'
           '<span class="spacer"></span><span class="office-status" aria-live="polite"></span>'
           '<span class="office-dot"></span>' + button("save", "Save", primary=True) + "</div>")
    body = (f'<h1 class="visually-hidden">{escape(name)}</h1>{bar}<div class="vs-layout">{_main(data)}{_sidebar()}'
            "</div>" + island(LABELS))
    island_data = json_island(json.dumps(data, ensure_ascii=False, separators=(",", ":")))
    scripts = "\n".join(asset(script) for script in ("office.js", "voice_samples.js", "voice_labels.js", "voice.js",
                                                      "voice_paragraph.js", "voice_words.js"))
    return page(name, body, asset("office.css") + asset("voice.css"), scripts, island_data)


def render(source: Source, title: str = "") -> Files:
    data, folded, _ = read(source)
    files: dict = kept_sources(source)
    try:
        same = not folded and json.loads(text_of(source, ENTRY)) == data
    except ValueError:
        same = False
    if not same:
        files[ENTRY] = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    files.update({path: None for path in folded})
    files["index.html"] = render_page(source, title).encode("utf-8")
    return files


def validate(source: Source) -> list[str]:
    return size_problems(source) + read(source)[2]


def blank(title: str = "", language: str = "") -> dict[str, str]:
    return {ENTRY: json.dumps(normalize({"voice": DEFAULT_VOICE}), ensure_ascii=False)}


def audio_assets(source: Source) -> tuple[str, ...]:
    """The asset id of the newest generation's audio (the history's first entry), () when nothing was generated."""
    history = load(source)["history"]
    return (history[0]["asset_id"],) if history else ()


def _audio(fmt: str):
    media = {"wav": "audio/wav", "mp3": "audio/mpeg"}[fmt]

    def run(source: Source, title: str) -> ExportResult:
        history = load(source)["history"]
        found = source.get(f"_assets/{history[0]['asset_id']}") if history else None
        if not found:
            return ExportResult(False, message="No audio yet: write a text and press Generate in the studio")
        data = found if isinstance(found, bytes) else str(found).encode("utf-8")
        if history[0]["format"] != fmt:
            from engine.assistant.artifacts.runtime import speech_audio
            data = speech_audio.to_mp3(data) if fmt == "mp3" else speech_audio.convert(data, ".mp3", ["-ac", "1"], ".wav")
            if data is None:
                return ExportResult(False, message="MP3 needs ffmpeg, which is not on this computer")
        return ExportResult(True, f"{slug(title or 'voice')}.{fmt}", media, data)

    return Export(fmt, media, run)


EXPORTS = {
    "txt": text_export("txt", "text/plain; charset=utf-8", lambda source, title: load(source)["text"].encode("utf-8")),
    "json": text_export("json", "application/json",
                        lambda source, title: json.dumps(load(source), ensure_ascii=False, indent=1).encode("utf-8")),
    "html": text_export("html", "text/html; charset=utf-8",
                        lambda source, title: render_page(source, title).encode("utf-8")),
    "wav": _audio("wav"),
    "mp3": _audio("mp3"),
}

KIND = Kind("voice", ENTRY, render, validate, EXPORTS,
            "a text-to-speech studio (voice.json or script.txt): CarlEgid's voices, voice cloning for the owner",
            blank=blank, capabilities=CAPABILITIES)
