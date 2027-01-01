"""
Writers of the speaker transcript. Every writer returns the file content (bytes for DOCX and QDPX, else text);
write() puts it into a folder under a name that never replaces an existing file.

  txt / md     one paragraph per speaker turn: "[hh:mm:ss] Name: text" (Markdown: "**Name** [hh:mm:ss]")
  json         the transcript itself (the input of rename / export / anonymize)
  docx         the same as txt as a Word document (python-docx, when installed)
  srt / vtt    subtitles with the speaker's name: "Name: text" (SRT), the WebVTT voice tag <v Name> (VTT); cues
               split and wrapped to the subtitles limits (engine/formats/subtitles)
  eaf          ELAN 3.0: one time-aligned tier per speaker (PARTICIPANT = the name), times in milliseconds
  textgrid     Praat TextGrid (long format): one interval tier per speaker; the gaps are empty intervals, so every
               tier covers 0..duration without holes as Praat requires
  rttm         the standard diarization format: SPEAKER <file> 1 <onset> <duration> <NA> <NA> <name> <NA> <NA>
  qdpx         REFI-QDA project (zip: project.qde + sources/<guid>.txt): the transcript as a text source, one code per
               speaker, every turn a coded selection (character offsets), opened by ATLAS.ti, MAXQDA, NVivo, QualCoder
  iramuteq     IRaMuTeQ corpus: one text per speaker introduced by "**** *speaker_<name>" (names reduced to letters,
               digits and "_", as IRaMuTeQ variables require), the text without "*" (reserved by IRaMuTeQ)
"""

from __future__ import annotations

import bisect
import io
import mimetypes
import re
import unicodedata
import uuid
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from engine.core.ids import utc_now_iso
from engine.assistant.speech.diarization.transcript import SpeakerTranscript

FORMATS = ("txt", "md", "json", "docx", "srt", "vtt", "eaf", "textgrid", "rttm", "qdpx", "iramuteq")
SUFFIXES = {"txt": ".txt", "md": ".md", "json": ".json", "docx": ".docx", "srt": ".srt", "vtt": ".vtt", "eaf": ".eaf",
            "textgrid": ".TextGrid", "rttm": ".rttm", "qdpx": ".qdpx", "iramuteq": "_iramuteq.txt"}
UUID_NAMESPACE = uuid.UUID("6f1b8f8e-6a43-4c3c-9d0e-2d5b7f1a9c21")


def clock(seconds: float) -> str:
    whole = int(max(0.0, seconds))
    return f"{whole // 3600:02d}:{whole // 60 % 60:02d}:{whole % 60:02d}"


def paragraphs(transcript: SpeakerTranscript) -> list[tuple[float, float, str, str]]:
    """Consecutive utterances of one speaker as one paragraph: (start, end, shown name, text)."""
    joined: list[list] = []
    for utterance in transcript.utterances:
        if joined and joined[-1][2] == utterance.speaker:
            joined[-1][1] = utterance.end
            joined[-1][3].append(utterance.text)
        else:
            joined.append([utterance.start, utterance.end, utterance.speaker, [utterance.text]])
    return [(start, end, transcript.shown(speaker), " ".join(texts)) for start, end, speaker, texts in joined]


def to_txt(transcript: SpeakerTranscript) -> str:
    return "\n\n".join(f"[{clock(start)}] {name}: {text}" for start, _, name, text in paragraphs(transcript)) + "\n"


def to_markdown(transcript: SpeakerTranscript) -> str:
    title = f"# Transcript with speakers{': ' + transcript.source if transcript.source else ''}\n\n"
    body = "\n\n".join(f"**{name}** [{clock(start)}]: {text}" for start, _, name, text in paragraphs(transcript))
    return title + body + "\n"


def to_docx(transcript: SpeakerTranscript) -> bytes:
    try:
        from docx import Document
    except ImportError as exc:
        raise ValueError("DOCX needs python-docx, not installed in CarlEgid's engine environment "
                         "(`python -m pip install python-docx`); the other formats work") from exc
    document = Document()
    document.add_heading(f"Transcript{': ' + transcript.source if transcript.source else ''}", level=1)
    for start, _, name, text in paragraphs(transcript):
        paragraph = document.add_paragraph()
        paragraph.add_run(f"[{clock(start)}] ")
        paragraph.add_run(f"{name}: ").bold = True
        paragraph.add_run(text)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def to_subtitles(transcript: SpeakerTranscript, fmt: str, limits=None) -> str:
    from engine.formats.subtitles import SubtitleLimits, cues_from_segments, write_subtitles

    limits = limits or SubtitleLimits()
    cues = []
    for utterance in transcript.utterances:
        name = transcript.shown(utterance.speaker)
        for cue in cues_from_segments([(utterance.start, utterance.end, utterance.text)], limits):
            cue.text = f"<v {name}>{cue.text}" if fmt == "vtt" else f"{name}: {cue.text}"
            cues.append(cue)
    cues.sort(key=lambda c: c.start)
    for current, following in zip(cues, cues[1:]):
        if current.end > following.start:
            current.end = max(current.start + 1, following.start)
    return write_subtitles(cues, fmt)


def _ms(seconds: float) -> int:
    return int(round(seconds * 1000))


class _SpeakerTexts:
    """
    The texts of one speaker's utterances that start inside a time range, in transcript order, found by bisection
    (the exports ask once per turn: a full scan of every utterance for every turn is quadratic on a long meeting).
    """

    def __init__(self, transcript: SpeakerTranscript):
        self._by_speaker: dict[str, tuple[list[float], list[tuple[int, str]]]] = {}
        grouped: dict[str, list[tuple[float, int, str]]] = {}
        for position, utterance in enumerate(transcript.utterances):
            grouped.setdefault(utterance.speaker, []).append((utterance.start, position, utterance.text))
        for speaker, items in grouped.items():
            items.sort(key=lambda item: (item[0], item[1]))
            self._by_speaker[speaker] = ([start for start, _, _ in items], [(pos, text) for _, pos, text in items])

    def between(self, speaker: str, low: float, high: float, low_inclusive: bool = True) -> list[str]:
        """Texts of `speaker` with low <= start < high (low < start when not low_inclusive), in transcript order."""
        starts, items = self._by_speaker.get(speaker, ([], []))
        first = bisect.bisect_left(starts, low) if low_inclusive else bisect.bisect_right(starts, low)
        last = bisect.bisect_left(starts, high)
        return [text for _, text in sorted(items[first:last])]


def to_eaf(transcript: SpeakerTranscript, media_name: str = "") -> str:
    slots: list[str] = []
    tiers: dict[str, list[str]] = {s.id: [] for s in transcript.speakers}
    annotation = 0
    spoken = _SpeakerTexts(transcript)
    for start, end, speaker in transcript.turns():
        if speaker not in tiers:
            continue
        texts = spoken.between(speaker, start, end + 1e-6)
        first, second = f"ts{len(slots) + 1}", f"ts{len(slots) + 2}"
        slots += [f'        <TIME_SLOT TIME_SLOT_ID="{first}" TIME_VALUE="{_ms(start)}"/>',
                  f'        <TIME_SLOT TIME_SLOT_ID="{second}" TIME_VALUE="{max(_ms(end), _ms(start) + 1)}"/>']
        annotation += 1
        tiers[speaker].append(
            f'        <ANNOTATION>\n            <ALIGNABLE_ANNOTATION ANNOTATION_ID="a{annotation}" '
            f'TIME_SLOT_REF1="{first}" TIME_SLOT_REF2="{second}">\n'
            f'                <ANNOTATION_VALUE>{escape(" ".join(texts))}</ANNOTATION_VALUE>\n'
            '            </ALIGNABLE_ANNOTATION>\n        </ANNOTATION>')
    media = ""
    if media_name:
        path = Path(media_name)
        url = path.as_uri() if path.is_absolute() else path.name
        mime = mimetypes.guess_type(path.name)[0] or "unknown"
        media = (f'        <MEDIA_DESCRIPTOR MEDIA_URL={quoteattr(url)} MIME_TYPE={quoteattr(mime)} '
                 f'RELATIVE_MEDIA_URL={quoteattr("./" + path.name)}/>\n')
    tier_xml = []
    for speaker in transcript.speakers:
        name = speaker.shown
        body = "\n".join(tiers[speaker.id])
        tier_xml.append(f'    <TIER LINGUISTIC_TYPE_REF="default-lt" PARTICIPANT={quoteattr(name)} '
                        f'TIER_ID={quoteattr(name)}>' + (f"\n{body}\n    </TIER>" if body else "</TIER>"))
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<ANNOTATION_DOCUMENT AUTHOR="CarlEgid" DATE="{utc_now_iso()}" FORMAT="3.0" VERSION="3.0" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
            'xsi:noNamespaceSchemaLocation="http://www.mpi.nl/tools/elan/EAFv3.0.xsd">\n'
            f'    <HEADER MEDIA_FILE="" TIME_UNITS="milliseconds">\n{media}'
            f'        <PROPERTY NAME="lastUsedAnnotationId">{annotation}</PROPERTY>\n    </HEADER>\n'
            "    <TIME_ORDER>\n" + "\n".join(slots) + ("\n" if slots else "") + "    </TIME_ORDER>\n"
            + "\n".join(tier_xml) + ("\n" if tier_xml else "")
            + '    <LINGUISTIC_TYPE GRAPHIC_REFERENCES="false" LINGUISTIC_TYPE_ID="default-lt" TIME_ALIGNABLE="true"/>\n'
            '    <CONSTRAINT DESCRIPTION="Time subdivision of parent annotation\'s time interval, no time gaps allowed '
            'within this interval" STEREOTYPE="Time_Subdivision"/>\n'
            '    <CONSTRAINT DESCRIPTION="Symbolic subdivision of a parent annotation. Annotations refering to the same '
            'parent are ordered" STEREOTYPE="Symbolic_Subdivision"/>\n'
            '    <CONSTRAINT DESCRIPTION="1-1 association with a parent annotation" STEREOTYPE="Symbolic_Association"/>\n'
            '    <CONSTRAINT DESCRIPTION="Time alignable annotations within the parent annotation\'s time interval, gaps '
            'are allowed" STEREOTYPE="Included_In"/>\n'
            "</ANNOTATION_DOCUMENT>\n")


def _praat(text: str) -> str:
    return '"' + text.replace('"', '""') + '"'


def to_textgrid(transcript: SpeakerTranscript) -> str:
    duration = max([transcript.duration_s] + [u.end for u in transcript.utterances] + [0.001])
    tiers = []
    spoken = _SpeakerTexts(transcript)
    turns = transcript.turns()
    for speaker in transcript.speakers:
        intervals: list[tuple[float, float, str]] = []
        cursor = 0.0
        for start, end, who in turns:
            if who != speaker.id:
                continue
            start = max(start, cursor)
            if end <= start:
                continue
            if start > cursor:
                intervals.append((cursor, start, ""))
            texts = spoken.between(who, start - 1e-6, end)
            intervals.append((start, end, " ".join(texts)))
            cursor = end
        if cursor < duration:
            intervals.append((cursor, duration, ""))
        lines = ['        class = "IntervalTier"', f"        name = {_praat(speaker.shown)}",
                 "        xmin = 0", f"        xmax = {duration:.3f}",
                 f"        intervals: size = {len(intervals)}"]
        for number, (start, end, text) in enumerate(intervals, 1):
            lines += [f"        intervals [{number}]:", f"            xmin = {start:.3f}", f"            xmax = {end:.3f}",
                      f"            text = {_praat(text)}"]
        tiers.append(lines)
    out = ['File type = "ooTextFile"', 'Object class = "TextGrid"', "", "xmin = 0", f"xmax = {duration:.3f}",
           "tiers? <exists>", f"size = {len(tiers)}", "item []:"]
    for number, lines in enumerate(tiers, 1):
        out.append(f"    item [{number}]:")
        out += lines
    return "\n".join(out) + "\n"


def _token(text: str) -> str:
    return re.sub(r"\s+", "_", text.strip()) or "NA"


def to_rttm(transcript: SpeakerTranscript, file_id: str = "") -> str:
    file_id = _token(file_id or Path(transcript.source).stem or "audio")
    return "".join(f"SPEAKER {file_id} 1 {start:.3f} {max(0.0, end - start):.3f} <NA> <NA> "
                   f"{_token(transcript.shown(speaker))} <NA> <NA>\n"
                   for start, end, speaker in transcript.turns() if speaker)


def _guid(*parts: str) -> str:
    return str(uuid.uuid5(UUID_NAMESPACE, "|".join(parts))).upper()


def to_qdpx(transcript: SpeakerTranscript, project_name: str = "") -> bytes:
    name = project_name or Path(transcript.source).stem or "Transcript"
    text_parts, selections = [], []
    position = 0
    for index, (start, _end, shown, text) in enumerate(paragraphs(transcript)):
        line = f"[{clock(start)}] {shown}: {text}"
        speaker_line_start = position + len(f"[{clock(start)}] {shown}: ")
        selections.append((index, shown, speaker_line_start, position + len(line)))
        text_parts.append(line)
        position += len(line) + 1                        # the "\n" between paragraphs
    plain = "\n".join(text_parts)
    user = _guid(name, "user")
    source = _guid(name, "source")
    codes = {s.shown: _guid(name, "code", s.id) for s in transcript.speakers}
    code_xml = "".join(f'      <Code guid="{guid}" name={quoteattr("Speaker: " + shown)} isCodable="true"/>\n'
                       for shown, guid in codes.items())
    selection_xml = "".join(
        f'      <PlainTextSelection guid="{_guid(name, "sel", str(i))}" name={quoteattr(shown + " " + str(i + 1))} '
        f'startPosition="{begin}" endPosition="{end}" creatingUser="{user}">\n'
        f'        <Coding guid="{_guid(name, "coding", str(i))}" creatingUser="{user}">'
        f'<CodeRef targetGUID="{codes.get(shown, "")}"/></Coding>\n      </PlainTextSelection>\n'
        for i, shown, begin, end in selections if shown in codes)
    project = ('<?xml version="1.0" encoding="utf-8"?>\n'
               f'<Project name={quoteattr(name)} origin="CarlEgid" creationDateTime="{utc_now_iso()}" '
               'xmlns="urn:QDA-XML:project:1.0">\n'
               f'  <Users>\n    <User guid="{user}" name="CarlEgid"/>\n  </Users>\n'
               f"  <CodeBook>\n    <Codes>\n{code_xml}    </Codes>\n  </CodeBook>\n"
               f'  <Sources>\n    <TextSource guid="{source}" name={quoteattr(name)} '
               f'plainTextPath="internal://{source}.txt" creatingUser="{user}">\n{selection_xml}    </TextSource>\n'
               "  </Sources>\n</Project>\n")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("project.qde", project)
        archive.writestr(f"sources/{source}.txt", plain)
    return buffer.getvalue()


def iramuteq_variable(text: str) -> str:
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9]+", "_", plain).strip("_") or "unknown"


def to_iramuteq(transcript: SpeakerTranscript) -> str:
    by_speaker: dict[str, list[str]] = {}
    for utterance in transcript.utterances:
        by_speaker.setdefault(transcript.shown(utterance.speaker), []).append(utterance.text)
    texts = []
    for shown, parts in by_speaker.items():
        body = re.sub(r"\s+", " ", " ".join(parts).replace("*", " ")).strip()
        texts.append(f"**** *speaker_{iramuteq_variable(shown)}\n{body}")
    return "\n\n".join(texts) + "\n"


def render(transcript: SpeakerTranscript, fmt: str, media_name: str = "", limits=None) -> str | bytes:
    fmt = fmt.lower()
    if fmt == "txt":
        return to_txt(transcript)
    if fmt == "md":
        return to_markdown(transcript)
    if fmt == "json":
        return transcript.to_json()
    if fmt == "docx":
        return to_docx(transcript)
    if fmt in ("srt", "vtt"):
        return to_subtitles(transcript, fmt, limits)
    if fmt == "eaf":
        return to_eaf(transcript, media_name)
    if fmt == "textgrid":
        return to_textgrid(transcript)
    if fmt == "rttm":
        return to_rttm(transcript, Path(media_name).stem if media_name else "")
    if fmt == "qdpx":
        return to_qdpx(transcript)
    if fmt == "iramuteq":
        return to_iramuteq(transcript)
    raise ValueError(f"unknown format {fmt}: use {', '.join(FORMATS)}")


def write(transcript: SpeakerTranscript, folder: Path, stem: str, formats, media_name: str = "",
          limits=None) -> tuple[list[Path], list[str]]:
    """Writes the formats into folder (never replacing a file); returns (files written, problems)."""
    from engine.tools.media.subtitles import unique_output

    files, problems = [], []
    for fmt in dict.fromkeys(str(f).lower().strip(". ") for f in formats):
        if fmt not in FORMATS:
            problems.append(f"{fmt}: unknown format (use {', '.join(FORMATS)})")
            continue
        try:
            content = render(transcript, fmt, media_name, limits)
        except ValueError as exc:
            problems.append(f"{fmt}: {exc}")
            continue
        suffix = SUFFIXES[fmt]
        target = unique_output(folder, stem, suffix)
        if isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content, encoding="utf-8")
        files.append(target)
    return files, problems


def read(path: Path) -> SpeakerTranscript:
    return SpeakerTranscript.from_json(path.read_text(encoding="utf-8"))
