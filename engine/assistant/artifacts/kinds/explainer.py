"""
The animated explanation kind ("Spiegazione animata"): a concept explained step by step by shapes, arrows, labels and
captions that appear and move, with play, pause, step, scrub and speed. Diagrammatic only: no picture, no person, no
scene; a turn about news or real events is refused before publishing (engine/tools/artifacts/kind_steps.py), so an
animation never shows what nobody saw.

  explainer.md    the source (explainer_text.parse): shapes, then one step per line ('A -> B [label] | caption')
  render          {"index.html": the page, the sources kept}: the diagram drawn here, twice (a wide frame and a
                  narrow one for a phone, CSS picks by the window's shape), every shape and arrow knowing the step it
                  appears in; the steps listed as text (the page reads without the script);
                  assets/explainer.js plays them: arrows drawn, shapes lit, a dot running along the arrow of the step
  narration       each step's caption (or its 'say:' line, narration_texts) read aloud by CarlEgid's local voices:
                  the owner (or an editor) presses "Generate narration" in the page (assets/explainer_narrate.js,
                  loaded for them only, through kinds/edit_kit.py), the steps go as one job into the voice studio's
                  queue (the `speech` capability, declared by the kind: runtime/speech.py, one synthesis at a time,
                  cancellable), and the audio lands in the asset store; narration.json names it, its voice and each
                  step's [start, end] with the text it says. A step whose text changed since is not narrated (it
                  plays silent) until the narration is generated again. The page plays each step's part with the step
                  (assets/explainer.js), and a step lasts at least as long as its part
  EXPORTS         html (the page), md (the source), json (the parsed steps), svg (the whole diagram, every step shown),
                  mp4 (the animation played through, every step with its caption: page_media.page_mp4 records the
                  page in its recording mode, `timings` long, at most MAX_VIDEO_SECONDS; narrated, every step lasts
                  its narration and the audio is mixed under the video with ffmpeg, at most MAX_NARRATED_SECONDS)
"""

from __future__ import annotations

import json
import math
from functools import cache
from html import escape

from engine.assistant.artifacts.kinds import edit_kit, kind_code, lenient
from engine.assistant.artifacts.kinds.base import (Export, ExportResult, Files, Kind, Source, asset, kept_sources,
                                                   size_problems, slug, text_export, text_of)
from engine.assistant.artifacts.kinds.explainer_text import (MAX_STEPS, NARROW, WIDE, parse, placed, to_markdown,
                                                             wrapped)
from engine.assistant.artifacts.kinds.page_text import island, span
from engine.assistant.artifacts.kinds.theme import json_island, page
from engine.core.i18n import mark

ENTRY = "explainer.md"
NARRATION = "narration.json"
CAPABILITIES = {"speech": True}
# the video: each step held long enough to read its caption, the whole at most MAX_VIDEO_SECONDS
STEP_SECONDS = (2.4, 5.5)                 # a step's shortest and longest time on screen
MIN_STEP_SECONDS = 1.2                    # a long explanation's steps are shortened, never below this
INTRO_SECONDS, END_SECONDS = 0.8, 2.0     # the diagram's glimpse before the first step, the last step held
MAX_VIDEO_SECONDS = 50.0
MAX_NARRATED_SECONDS = 180.0              # a narrated video: every step as long as its voice, up to this (owner, 2026-12-16)
NARRATION_GAP = 0.5                       # the breath after a step's narration before the next step
VIDEO_FPS = 12
SPEEDS = (0.5, 1.0, 1.5, 2.0)
SIZES = {"box": (150, 62), "circle": (128, 76), "diamond": (164, 86), "store": (140, 74)}
NARROW_SCALE = 0.84
EMPTY = "This explanation has no steps yet: ask CarlEgid to explain a concept step by step."
LABELS = (
    mark("Animated explanation"), mark("Play"), mark("Pause"), mark("Previous step"), mark("Next step"),
    mark("Start again"), mark("Explanation step"), mark("Step {current} of {count}"), mark("All the steps"),
    mark("Speed"), mark("Press play, or go step by step."), mark("The end: every step is on the diagram."), mark("Keys"),
    mark("play / pause"), mark("previous / next"), mark("first / last"), mark("Diagram"),
    mark("This explanation has no steps yet: ask CarlEgid to explain a concept step by step."), mark("Narration"),
)
# the narration panel (assets/explainer_narrate.js, for the owner or an editor; the voices' neutral labels too)
NARRATE_LABELS = (
    mark("Narration"), mark("Generate narration"), mark("Generate the narration again"), mark("Cancel"),
    mark("Voice"), mark("Waiting: {count} ahead in the queue"), mark("Sentence {done} of {total}"),
    mark("Narrated: {count} of {total} steps"), mark("Cancelled"), mark("Narration saved"),
    mark("Not narrated yet: each step's caption, or its 'say:' line, is read aloud by a voice of this computer."),
    mark("{count} steps changed since the narration: generate it again to narrate them"),
    mark("No step has a caption to say"), mark("The narration could not be matched to the steps: generate it again"),
    mark("Not generated: {reason}"), mark("Remove the narration"), mark("Narration removed"),
    mark("Open this AppliCE in CarlEgid to generate audio."), mark("No voices available yet."),
    mark("The owner has not allowed generating audio from a shared link."),
    mark("Italian"), mark("English"), mark("Spanish"), mark("French"), mark("German"), mark("Portuguese"),
    mark("Japanese"), mark("Chinese"), mark("Hindi"), mark("Multilingual"), mark("Female"), mark("Male"),
    mark("female {n}"), mark("male {n}"), mark("voice {n}"),
)
NARRATE_SCRIPTS = ("voice_labels.js", "explainer_narrate.js")
NARRATE_STYLES = ("explainer_narrate.css",)



def read(source: Source) -> tuple[dict, list[str]]:
    text = lenient.strip_fences(text_of(source, ENTRY))
    if ENTRY not in source:
        return parse(""), [f"an animated explanation needs {ENTRY}: '# Title', 'box: Name' lines, then one step per "
                           "line: 'A -> B [label] | caption'"]
    data = parse(text)
    plain = [line for line in text.splitlines() if line.strip() and not line.lstrip().startswith(("#", "<!--"))]
    if not data["steps"] and len(plain) > 1:
        return data, [f"{ENTRY}: no step found: write one per line, 'A -> B [label] | caption' or 'A | caption'"]
    if len([line for line in plain if "->" in line or "|" in line]) > MAX_STEPS + len(data["shapes"]):
        return data, [f"{ENTRY}: at most {MAX_STEPS} steps: split the explanation in two"]
    return data, []


def narration_texts(data: dict) -> list[str]:
    """What each step's narration says: its 'say:' line, else its caption ("" = the step is silent)."""
    return [step.get("say") or step["caption"] for step in data["steps"]]


def _seconds(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return round(number, 3) if 0 <= number <= 86_400 else None


def narration(source: Source, data: dict) -> dict | None:
    """{"asset_id", "voice", "spans": [[start, end] | None per step]} of narration.json, a step's span kept only
    while its text is the one said; None when no step is narrated."""
    text = text_of(source, NARRATION)
    if not text.strip():
        return None
    try:
        value = json.loads(text)
    except ValueError:
        return None
    if not isinstance(value, dict):
        return None
    asset_id = "".join(char for char in str(value.get("asset_id") or "") if char.isalnum() or char in "_-")[:64]
    said = value.get("steps") if isinstance(value.get("steps"), list) else []
    spans: list = []
    for index, wanted in enumerate(narration_texts(data)):
        entry = said[index] if index < len(said) and isinstance(said[index], dict) else {}
        start, end = _seconds(entry.get("start")), _seconds(entry.get("end"))
        same = wanted and entry.get("text") == wanted and start is not None and end is not None and end > start
        spans.append([start, end] if same else None)
    if not asset_id or not any(spans):
        return None
    return {"asset_id": asset_id, "voice": str(value.get("voice") or "")[:80], "spans": spans}


def audio_assets(source: Source) -> tuple[str, ...]:
    """The narration's audio in the asset store (rendering.export_assets: the mp4 export mixes it in)."""
    found = narration(source, read(source)[0])
    return (found["asset_id"],) if found else ()


# ----- geometry ----------------------------------------------------------------------------------------------------

def _size(form: str, scale: float) -> tuple[float, float]:
    width, height = SIZES.get(form, SIZES["box"])
    return width * scale, height * scale


def _edge_point(center: list[float], toward: tuple[float, float], form: str, scale: float) -> tuple[float, float]:
    """Where the line from the shape's centre toward a point leaves its outline (with a small gap)."""
    x, y = center
    dx, dy = toward[0] - x, toward[1] - y
    length = math.hypot(dx, dy) or 1.0
    ux, uy = dx / length, dy / length
    half_w, half_h = (value / 2 for value in _size(form, scale))
    if form == "circle":
        reach = 1 / math.sqrt((ux / half_w) ** 2 + (uy / half_h) ** 2)
    elif form == "diamond":
        reach = 1 / (abs(ux) / half_w + abs(uy) / half_h)
    else:
        reach = min(half_w / abs(ux) if ux else math.inf, half_h / abs(uy) if uy else math.inf)
    reach += 7
    return x + ux * reach, y + uy * reach


def _curve(first: list[float], second: list[float], forms: tuple[str, str], scale: float,
           bend: float) -> tuple[str, tuple[float, float]]:
    """(the path from one shape to the other, bent to its left, and the label's spot at its middle)."""
    mid_x, mid_y = (first[0] + second[0]) / 2, (first[1] + second[1]) / 2
    dx, dy = second[0] - first[0], second[1] - first[1]
    length = math.hypot(dx, dy) or 1.0
    control = (mid_x - dy / length * bend * length, mid_y + dx / length * bend * length)
    start = _edge_point(first, control, forms[0], scale)
    end = _edge_point(second, control, forms[1], scale)
    label = (0.25 * start[0] + 0.5 * control[0] + 0.25 * end[0], 0.25 * start[1] + 0.5 * control[1] + 0.25 * end[1])
    return (f"M{start[0]:.1f},{start[1]:.1f} Q{control[0]:.1f},{control[1]:.1f} {end[0]:.1f},{end[1]:.1f}",
            label)


def _outline(form: str, x: float, y: float, scale: float) -> str:
    width, height = _size(form, scale)
    left, top = x - width / 2, y - height / 2
    if form == "circle":
        return f'<ellipse class="ex-o" cx="{x:.1f}" cy="{y:.1f}" rx="{width / 2:.1f}" ry="{height / 2:.1f}"/>'
    if form == "diamond":
        return (f'<path class="ex-o" d="M{x:.1f},{top:.1f} L{left + width:.1f},{y:.1f} L{x:.1f},{top + height:.1f} '
                f'L{left:.1f},{y:.1f} Z"/>')
    if form == "store":
        lip = 9 * scale
        return (f'<path class="ex-o" d="M{left:.1f},{top + lip:.1f} A{width / 2:.1f},{lip:.1f} 0 0 1 '
                f'{left + width:.1f},{top + lip:.1f} V{top + height - lip:.1f} A{width / 2:.1f},{lip:.1f} 0 0 1 '
                f'{left:.1f},{top + height - lip:.1f} Z"/><path class="ex-lip" d="M{left:.1f},{top + lip:.1f} '
                f'A{width / 2:.1f},{lip:.1f} 0 0 0 {left + width:.1f},{top + lip:.1f}"/>')
    return (f'<rect class="ex-o" x="{left:.1f}" y="{top:.1f}" width="{width:.1f}" height="{height:.1f}" '
            f'rx="{12 * scale:.1f}"/>')


def appears(data: dict) -> dict[str, int]:
    """The step (1-based) in which each shape first shows; 0 for the shapes no step names (shown from the start)."""
    found = {shape["id"]: 0 for shape in data["shapes"]}
    for number, step in enumerate(data["steps"], 1):
        for shape in step["focus"] + [end for edge in step["edges"] for end in edge[:2]]:
            if not found.get(shape):
                found[shape] = number
    return found


def diagram(data: dict, wide: bool = True, every: bool = False) -> str:
    """The diagram's SVG in one frame; `every` draws every step as shown (the svg export)."""
    width, height = WIDE if wide else NARROW
    scale = 1.0 if wide else NARROW_SCALE
    where = placed(data, wide)
    forms = {shape["id"]: shape["form"] for shape in data["shapes"]}
    first = appears(data)
    shown = " ex-on" if every else ""
    edges = []
    pairs: dict[tuple[str, str], int] = {}
    for number, step in enumerate(data["steps"], 1):
        for index, (a, b, label, way) in enumerate(step["edges"]):
            key = (a, b)
            bend = 0.14 + 0.1 * pairs.get(key, 0)
            pairs[key] = pairs.get(key, 0) + 1
            path, spot = _curve(where[a], where[b], (forms[a], forms[b]), scale, bend)
            heads = {"to": ' marker-end="url(#ex-head)"', "back": ' marker-start="url(#ex-tail)"',
                     "both": ' marker-start="url(#ex-tail)" marker-end="url(#ex-head)"', "none": ""}[way]
            text = ""
            if label:
                size = len(label) * 6.6 * scale + 14
                text = (f'<g class="ex-lab"><rect x="{spot[0] - size / 2:.1f}" y="{spot[1] - 11 * scale:.1f}" '
                        f'width="{size:.1f}" height="{22 * scale:.1f}" rx="{11 * scale:.1f}"/>'
                        f'<text x="{spot[0]:.1f}" y="{spot[1] + 4 * scale:.1f}">{escape(label)}</text></g>')
            edges.append(f'<g class="ex-e{shown}" data-step="{number}" data-way="{way}" id="ex-{"w" if wide else "n"}'
                         f'e{number}-{index}"><path class="ex-line" d="{path}"{heads}/>{text}</g>')
    shapes = []
    for shape in data["shapes"]:
        x, y = where[shape["id"]]
        lines = wrapped(shape["name"])
        gap = 17 * scale
        top = y - (len(lines) - 1) * gap / 2 + 5 * scale
        words = "".join(f'<tspan x="{x:.1f}" y="{top + index * gap:.1f}">{escape(line)}</tspan>'
                        for index, line in enumerate(lines))
        note = (f'<text class="ex-note" x="{x:.1f}" y="{y + _size(shape["form"], scale)[1] / 2 + 19 * scale:.1f}">'
                f'{escape(shape["note"])}</text>') if shape["note"] else ""
        shapes.append(f'<g class="ex-s ex-{shape["form"]}{shown if first[shape["id"]] else " ex-on"}" '
                      f'data-id="{shape["id"]}" data-step="{first[shape["id"]]}">'
                      f'{_outline(shape["form"], x, y, scale)}<text class="ex-name">{words}</text>{note}</g>')
    markers = ('<defs><marker id="ex-head" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="11" '
               'markerHeight="11" markerUnits="userSpaceOnUse" orient="auto"><path d="M0,0 L10,5 L0,10 z"/></marker>'
               '<marker id="ex-tail" viewBox="0 0 10 10" refX="1.5" refY="5" markerWidth="11" markerHeight="11" '
               'markerUnits="userSpaceOnUse" orient="auto"><path d="M10,0 L0,5 L10,10 z"/></marker></defs>')
    frame = "wide" if wide else "narrow"
    return (f'<svg class="ex-svg ex-{frame}" viewBox="0 0 {width} {height}" role="img" data-t-label="Diagram" '
            f'aria-label="Diagram" xmlns="http://www.w3.org/2000/svg">{markers}<g class="ex-edges">{"".join(edges)}'
            f'</g><g class="ex-shapes">{"".join(shapes)}</g><circle class="ex-dot" r="6" cx="-20" cy="-20"/></svg>')


# ----- the page ----------------------------------------------------------------------------------------------------

def _button(name: str, label: str, icon: str) -> str:
    return (f'<button type="button" class="ex-{name}" data-t-label="{label}" data-t-title="{label}" '
            f'aria-label="{label}" title="{label}"><svg viewBox="0 0 24 24" aria-hidden="true">{icon}</svg></button>')


ICONS = {
    "restart": '<path d="M5 12a7 7 0 1 0 2.1-5M5 4v4h4" fill="none" stroke="currentColor" stroke-width="2" '
               'stroke-linecap="round" stroke-linejoin="round"/>',
    "prev": '<path d="M6 5v14M18 5 9 12l9 7z" fill="currentColor" stroke="currentColor" stroke-width="1.5" '
            'stroke-linejoin="round"/>',
    "play": '<path class="ex-i-play" d="M8 5.5v13l10.5-6.5z"/><path class="ex-i-pause" d="M7 5h3.6v14H7zM13.4 5H17v14h-3.6z"/>',
    "next": '<path d="M18 5v14M6 5l9 7-9 7z" fill="currentColor" stroke="currentColor" stroke-width="1.5" '
            'stroke-linejoin="round"/>',
    "voice": '<path d="M4 9.5h3.5L12 5.5v13l-4.5-4H4z" fill="currentColor"/><path class="ex-i-waves" d="M15.5 9a4 4 0 0 1 '
             '0 6M18 6.5a7.5 7.5 0 0 1 0 11" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/>'
             '<path class="ex-i-mute" d="M16 9.5l5 5M21 9.5l-5 5" fill="none" stroke="currentColor" stroke-width="2" '
             'stroke-linecap="round"/>',
}


def step_text(step: dict, names: dict[str, str]) -> str:
    """What a step says: its caption, else what it draws (its arrows "A → B", or its shapes), never an empty line."""
    if step["caption"]:
        return step["caption"]
    edges = step["edges"]
    if edges:
        return names.get(edges[0][0], "") + "".join(f" → {names.get(edge[1], '')}" for edge in edges)
    return ", ".join(names.get(shape, "") for shape in step["focus"])


def timings(data: dict, spans: list | None = None) -> list[float]:
    """Seconds each step stays on screen in the video: its caption's words and its arrows, within STEP_SECONDS, all
    shortened together when the whole would pass MAX_VIDEO_SECONDS. Narrated (`spans`: each step's [start, end] in
    its audio, or None), a step lasts at least its narration and NARRATION_GAP, and nothing is shortened."""
    low, high = STEP_SECONDS
    times = [min(high, max(low, 1.6 + 0.24 * len(step["caption"].split()) + 0.4 * len(step["edges"])))
             for step in data["steps"]]
    if spans:
        return [round(max(value, span[1] - span[0] + NARRATION_GAP) if span else value, 2)
                for value, span in zip(times, spans)]
    room = MAX_VIDEO_SECONDS - INTRO_SECONDS - END_SECONDS
    if sum(times) > room:
        share = room / sum(times)
        times = [max(MIN_STEP_SECONDS, value * share) for value in times]
    return [round(value, 2) for value in times]


def video_seconds(data: dict, spans: list | None = None) -> float:
    whole = INTRO_SECONDS + sum(timings(data, spans)) + END_SECONDS
    return whole if spans else min(MAX_VIDEO_SECONDS, whole)


def render_page(source: Source, title: str = "", recording: bool = False, marker: str = "",
                narrated: bool = False) -> str:
    """The page; recording=True the video's page (the mp4 export): no controls, the steps played through at once
    (narrated=True: each step as long as its narration); `marker` the narration panel's (edit_kit.editor)."""
    data = read(source)[0]
    voiced = narration(source, data)
    names = {shape["id"]: shape["name"] for shape in data.get("shapes") or []}
    name = data["title"] or title.strip() or "Animated explanation"
    total = len(data["steps"])
    subtitle = f'<p class="ex-sub">{escape(data["subtitle"])}</p>' if data["subtitle"] else ""
    steps = "".join(f'<li><button type="button" class="ex-step" data-n="{number}">'
                    f'<span class="ex-num">{number}</span><span class="ex-cap">{escape(step_text(step, names)) or "·"}</span>'
                    f'</button></li>' for number, step in enumerate(data["steps"], 1))
    if not total:
        body = (f'<div class="ex ex-none"><header class="ex-top"><p class="ex-kind">{span("Animated explanation")}</p>'
                f'<h1>{escape(name)}</h1>{subtitle}</header><p class="ex-empty">{span(EMPTY)}</p></div>'
                + island(LABELS, common=False))
        return page(name, body, asset("explainer.css"))
    voice_button = (_button("voice", "Narration", ICONS["voice"]).replace("<button ", '<button aria-pressed="true" ', 1)
                    if voiced and not recording else "")
    speeds = "".join(f'<option value="{speed}"{" selected" if speed == 1.0 else ""}>{speed:g}×</option>'
                     for speed in SPEEDS)
    controls = (f'<div class="ex-bar" hidden>{_button("restart", "Start again", ICONS["restart"])}'
                f'{_button("prev", "Previous step", ICONS["prev"])}{_button("play", "Play", ICONS["play"])}'
                f'{_button("next", "Next step", ICONS["next"])}'
                f'<input class="ex-scrub" type="range" min="0" max="{total}" value="0" step="1" '
                f'data-t-label="Explanation step" aria-label="Explanation step" aria-valuetext="0 / {total}">'
                f'<span class="ex-count" aria-hidden="true">0 / {total}</span>'
                f'{voice_button}<select class="ex-speed" data-t-label="Speed" aria-label="Speed">{speeds}</select></div>')
    stage = (f'<div class="ex-stage">{diagram(data, True)}{diagram(data, False)}'
             f'<button type="button" class="ex-big" hidden data-t-label="Play" aria-label="Play">'
             f'<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 5.5v13l10.5-6.5z"/></svg></button></div>')
    caption = (f'<div class="ex-caption" aria-live="polite"><p class="ex-where"></p>'
               f'<p class="ex-say">{span("Press play, or go step by step.")}</p></div>')
    keys = (f'<p class="ex-keys" hidden>{span("Keys")}: <kbd>Space</kbd> {span("play / pause")} · <kbd>←</kbd>'
            f'<kbd>→</kbd> {span("previous / next")} · <kbd>Home</kbd><kbd>End</kbd> {span("first / last")}</p>')
    payload = {"steps": [{"focus": step["focus"], "edges": len(step["edges"]), "words": len(step["caption"].split())}
                         for step in data["steps"]]}
    if voiced and not recording:
        payload["narration"] = {"src": voiced["asset_id"], "steps": voiced["spans"]}
    if recording:
        spans = voiced["spans"] if voiced and narrated else None
        payload["record"] = {"intro": round(INTRO_SECONDS * 1000), "steps": [round(value * 1000)
                                                                            for value in timings(data, spans)]}
    body = (f'{marker}<div class="ex{" ex-recording" if recording else ""}"><header class="ex-top"><p class="ex-kind">{span("Animated explanation")}</p>'
            f'<h1>{escape(name)}</h1>{subtitle}</header><div class="ex-main"><section class="ex-show">{stage}'
            f'{caption}{controls}</section>'
            f'<nav class="ex-list" data-t-label="All the steps" aria-label="All the steps"><h2>{span("All the steps")}</h2><ol>{steps}</ol></nav></div>{keys}</div>'
            f'<script type="application/json" id="ex-data">'
            f'{json_island(json.dumps(payload, separators=(",", ":")))}</script>')
    return kind_code.page(page_code(), name, body, standalone=not marker)


@cache
def page_code() -> kind_code.Code:
    """The page-independent part of every explanation's page with steps (kind_code.py): its scripts and labels, its
    style sheet and the narration panel it loads for the owner; the same bytes for every explanation."""
    script = "\n".join(asset(name) for name in ("applice_kit.js", "explainer.js", edit_kit.BOOT))
    return kind_code.build("explainer", script, asset("explainer.css"), LABELS, common=False,
                           parts=(edit_kit.code("explainer", NARRATE_SCRIPTS, NARRATE_STYLES, NARRATE_LABELS),))


def _mp4(source: Source, title: str) -> ExportResult:
    from engine.assistant.artifacts.kinds.page_media import page_mp4, with_audio
    data = read(source)[0]
    if not data["steps"]:
        return ExportResult(False, message="this explanation has no steps yet: there is nothing to animate")
    name = f"{slug(title or data['title'] or 'explanation')}.mp4"
    voiced = narration(source, data)
    sound = source.get(f"_assets/{voiced['asset_id']}") if voiced else None
    if not voiced or not isinstance(sound, bytes):
        return page_mp4({"index.html": render_page(source, title, recording=True).encode("utf-8")}, name,
                        seconds=video_seconds(data), fps=VIDEO_FPS, limit=MAX_VIDEO_SECONDS, relative=True)
    seconds = video_seconds(data, voiced["spans"])
    if seconds > MAX_NARRATED_SECONDS:
        return ExportResult(False, message=f"With its narration this video would last {seconds:.0f} seconds: at most "
                                           f"{MAX_NARRATED_SECONDS:.0f} can be recorded. Shorten the steps' texts, or "
                                           "remove the narration to export the video without it")
    made = page_mp4({"index.html": render_page(source, title, recording=True, narrated=True).encode("utf-8")}, name,
                    seconds=seconds, fps=VIDEO_FPS, limit=MAX_NARRATED_SECONDS, relative=True)
    if not made.ok:
        return made
    from engine.assistant.artifacts.runtime import speech_audio
    at, parts = INTRO_SECONDS, []
    for part, length in zip(voiced["spans"], timings(data, voiced["spans"])):
        if part:
            parts.append((at, part[0], part[1]))
        at += length
    try:
        track = speech_audio.placed(sound, parts, seconds)
    except ValueError as error:
        return ExportResult(False, message=f"The narration's audio could not be read: {error}")
    mixed, problem = with_audio(made.content, track, seconds=seconds)
    if mixed is None:
        return ExportResult(False, message=f"The narration could not be mixed into the video (ffmpeg): {problem}")
    return ExportResult(True, name, "video/mp4", mixed)


def svg_export(source: Source, title: str = "") -> bytes:
    """The whole diagram, every step shown, with its own light styles (opens anywhere)."""
    styles = ("<style>.ex-o{fill:#fcfcfb;stroke:#2a78d6;stroke-width:2}.ex-lip{fill:none;stroke:#2a78d6;"
              "stroke-width:2}.ex-name{font:600 15px sans-serif;fill:#0b0b0b;text-anchor:middle}.ex-note{font:12px "
              "sans-serif;fill:#75746f;text-anchor:middle}.ex-line{fill:none;stroke:#52514e;stroke-width:2.4}"
              ".ex-lab rect{fill:#fff3c4}.ex-lab text{font:12px sans-serif;fill:#0b0b0b;text-anchor:middle}"
              "marker path{fill:#52514e}.ex-dot{display:none}</style>")
    drawn = diagram(read(source)[0], True, every=True)
    return drawn.replace("<defs>", styles + "<defs>", 1).replace(' data-t-label="Diagram"', "").encode("utf-8")


# ----- the kind ----------------------------------------------------------------------------------------------------

def render(source: Source, title: str = "") -> Files:
    files: dict = kept_sources(source)
    data = read(source)[0]
    marker = ""
    if data["steps"]:
        stored = text_of(source, NARRATION)
        try:
            kept = json.loads(stored) if stored.strip() else None
        except ValueError:
            kept = None
        marker, built = edit_kit.editor("explainer", NARRATE_SCRIPTS, NARRATE_STYLES, NARRATE_LABELS,
                                        {"texts": narration_texts(data), "narration": kept if isinstance(kept, dict) else None})
        files.update(built)
        files.update(kind_code.files(page_code()))
    files["index.html"] = render_page(source, title, marker=marker).encode("utf-8")
    return files


def validate(source: Source) -> list[str]:
    return size_problems(source) + read(source)[1]


def blank(title: str = "", language: str = "") -> dict[str, str]:
    return {ENTRY: f"# {title or 'Animated explanation'}\n\nbox: Start\nbox: End\n\n1. Start -> End | From the start to the end\n"}


EXPORTS = {
    "html": text_export("html", "text/html; charset=utf-8",
                        lambda source, title: render_page(source, title).encode("utf-8")),
    "md": text_export("md", "text/markdown; charset=utf-8",
                      lambda source, title: to_markdown(read(source)[0]).encode("utf-8")),
    "json": text_export("json", "application/json",
                        lambda source, title: json.dumps(read(source)[0], ensure_ascii=False, indent=1).encode()),
    "svg": text_export("svg", "image/svg+xml", svg_export),
    "mp4": Export("mp4", "video/mp4", _mp4),
}

KIND = Kind("explainer", ENTRY, render, validate, EXPORTS,
            "an animated explanation: shapes, arrows and captions that appear step by step, with play, pause, step "
            "and speed, narrated by a local voice; diagrams only, never news or real events (explainer.md)",
            blank=blank, capabilities=CAPABILITIES)
