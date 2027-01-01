"""
Audacity 3 projects (.aup3): a SQLite database (opened read-only through engine/formats/sqlite's guarded connection).

The project document is in the table "project" (or "autosave" after a crash): the column "dict" holds the names,
"doc" the document, both in Audacity's binary XML (ProjectSerializer): a stream of one-byte field types followed by
their values, little-endian:
  0 char size (1 byte: 1 = UTF-8, 2 = UTF-16, 4 = UTF-32 strings)   15 name (id u16, byte length u16, text)
  1 start tag (name id u16)  2 end tag (id u16)  3 string attribute (id u16, byte length i32, text)
  4 int (id, i32)  5 bool (id, u8)  6 long (id, i32)  7 long long (id, i64)  8 size_t (id, u32)
  9 float (id, f32, digits i32)  10 double (id, f64, digits i32)  11 data (length i32, text)  12 raw (length i32, text)
  13 push / 14 pop (no value).
The document gives the project rate, its tags, the wave tracks (name, mute, gain, pan, clips with their offset,
sample rate and number of samples), the label tracks (labels: time, end time, title -> markers), note tracks and the
realtime effects. The audio itself is in the table "sampleblocks": every block a clip uses must be there (missing
blocks are reported: a damaged project).
"""

from __future__ import annotations

import struct
from pathlib import Path

from engine.formats.musician_files.daw import Clip, DawError, DawTrack, Media, Project, finite_number

MAX_ELEMENTS = 2_000_000
MAX_BLOCK_IDS = 2_000_000
MAX_ELEMENT_TEXT = 64 * 1024                 # characters of data kept per element (nothing here reads more)


class _Element:
    __slots__ = ("tag", "attrs", "children", "text")

    def __init__(self, tag: str):
        self.tag = tag
        self.attrs: dict[str, object] = {}
        self.children: list[_Element] = []
        self.text = ""

    def iter(self, tag: str):
        stack = [self]
        while stack:
            element = stack.pop()
            if element.tag == tag:
                yield element
            stack.extend(reversed(element.children))


def decode(dict_blob: bytes, doc_blob: bytes) -> _Element:
    """The document tree of a project (DawError when the bytes are not Audacity's binary XML)."""
    names: dict[int, str] = {}
    state = {"char": 4}
    root = _Element("")
    stack = [root]
    count = 0

    def text(raw: bytes) -> str:
        codec = {1: "utf-8", 2: "utf-16-le", 4: "utf-32-le"}.get(state["char"], "utf-8")
        return raw.decode(codec, errors="replace")

    for blob in (dict_blob, doc_blob):
        pos = 0
        size = len(blob)

        def take(n: int) -> bytes:
            nonlocal pos
            if pos + n > size:
                raise DawError("the Audacity project document ends early")
            chunk = blob[pos:pos + n]
            pos += n
            return chunk

        while pos < size:
            kind = blob[pos]
            pos += 1
            count += 1
            if count > MAX_ELEMENTS:
                raise DawError("the Audacity project document is too large")
            if kind == 0:
                state["char"] = take(1)[0]
            elif kind == 15:
                key, length = struct.unpack("<HH", take(4))
                names[key] = text(take(length))
            elif kind == 1:
                element = _Element(names.get(struct.unpack("<H", take(2))[0], "?"))
                stack[-1].children.append(element)
                stack.append(element)
            elif kind == 2:
                take(2)
                if len(stack) > 1:
                    stack.pop()
            elif kind == 3:
                key, length = struct.unpack("<Hi", take(6))
                if not 0 <= length <= size:
                    raise DawError("damaged string in the Audacity project document")
                stack[-1].attrs[names.get(key, "?")] = text(take(length))
            elif kind in (4, 6):
                key, value = struct.unpack("<Hi", take(6))
                stack[-1].attrs[names.get(key, "?")] = value
            elif kind == 5:
                key, value = struct.unpack("<HB", take(3))
                stack[-1].attrs[names.get(key, "?")] = bool(value)
            elif kind == 7:
                key, value = struct.unpack("<Hq", take(10))
                stack[-1].attrs[names.get(key, "?")] = value
            elif kind == 8:
                key, value = struct.unpack("<HI", take(6))
                stack[-1].attrs[names.get(key, "?")] = value
            elif kind == 9:
                key, value, _ = struct.unpack("<Hfi", take(10))
                stack[-1].attrs[names.get(key, "?")] = value
            elif kind == 10:
                key, value, _ = struct.unpack("<Hdi", take(14))
                stack[-1].attrs[names.get(key, "?")] = value
            elif kind in (11, 12):
                length = struct.unpack("<i", take(4))[0]
                if not 0 <= length <= size:
                    raise DawError("damaged data in the Audacity project document")
                chunk = take(length)                 # always consumed; kept only up to the cap (appending to an
                if len(stack[-1].text) < MAX_ELEMENT_TEXT:   # attribute would copy it again at every field)
                    stack[-1].text += text(chunk[:MAX_ELEMENT_TEXT * 4])[:MAX_ELEMENT_TEXT - len(stack[-1].text)]
            elif kind in (13, 14):
                continue
            else:
                raise DawError(f"unknown field type {kind} in the Audacity project document (offset {pos - 1:,})")
    return root


def _num(element: _Element, name: str, default: float | None = None) -> float | None:
    value = finite_number(element.attrs.get(name))
    return default if value is None else value


def read_aup3(path: Path) -> Project:
    from engine.formats.sqlite.guard import SqliteError, fetch, open_readonly, run_guarded

    path = Path(path)
    try:
        connection, deadline, note = open_readonly(path, 30.0)
    except SqliteError as exc:
        raise DawError(f"not an Audacity project: {exc}") from exc
    try:
        tables = {row[0] for row in run_guarded(connection, deadline, "SELECT name FROM sqlite_master WHERE type='table'")}
        if "project" not in tables:
            raise DawError("not an Audacity 3 project (no 'project' table)")
        source = "project"
        rows, _ = fetch(run_guarded(connection, deadline, "SELECT dict, doc FROM project LIMIT 1"), deadline, 1)
        if "autosave" in tables:
            saved, _ = fetch(run_guarded(connection, deadline, "SELECT dict, doc FROM autosave LIMIT 1"), deadline, 1)
            if saved and (not rows or not rows[0][1]):
                rows, source = saved, "autosave"
        if not rows or not rows[0][1]:
            raise DawError("the Audacity project has no saved document")
        blocks: set[int] = set()
        if "sampleblocks" in tables:
            cursor = run_guarded(connection, deadline, "SELECT blockid FROM sampleblocks")
            found, more = fetch(cursor, deadline, MAX_BLOCK_IDS)
            blocks = {row[0] for row in found}
            block_check = not more
        else:
            block_check = False
    finally:
        connection.close()
    # bytes() of an integer column allocates that many zero bytes, of a text column raises TypeError (review 2026-10-29)
    if not all(isinstance(value, (bytes, type(None))) for value in rows[0][:2]):
        raise DawError("the Audacity project document is not stored as binary data")
    tree = decode(rows[0][0] or b"", rows[0][1])
    top = next((c for c in tree.children if c.tag == "project"), None)
    if top is None:
        raise DawError("the Audacity project document has no <project> element")
    rate = _num(top, "rate")
    project = Project("Audacity", path.stem, str(top.attrs.get("audacityversion") or top.attrs.get("version") or ""),
                      sample_rate=int(rate) if rate else None)
    if source == "autosave":
        project.warnings.append("read from the autosave (the project was not saved after the last change)")
    if note:
        project.warnings.append(note)
    tempo = _num(top, "time_signature_tempo")
    if tempo:
        project.tempo = tempo
        upper, lower = _num(top, "time_signature_upper"), _num(top, "time_signature_lower")
        if upper and lower:
            project.time_signature = (int(upper), int(lower))
    for tags in top.iter("tag"):
        if tags.attrs.get("name") and tags.attrs.get("value"):
            project.details[str(tags.attrs["name"]).lower()] = str(tags.attrs["value"])[:120]
    used: set[int] = set()
    end = 0.0
    for element in top.children:
        if element.tag == "wavetrack":
            track = DawTrack(str(element.attrs.get("name") or "Audio"), "audio", bool(element.attrs.get("mute")),
                             _num(element, "gain"), _num(element, "pan"))
            track_rate = _num(element, "rate") or rate or 44100
            for clip in element.iter("waveclip"):
                samples = sum((_num(seq, "numsamples") or 0) for seq in clip.iter("sequence"))
                offset = _num(clip, "offset", 0.0) or 0.0
                length = samples / track_rate if samples else None
                track.clips.append(Clip(str(clip.attrs.get("name") or ""), offset, length))
                if length:
                    end = max(end, offset + length)
                for block in clip.iter("waveblock"):
                    value = block.attrs.get("blockid")
                    if isinstance(value, int) and value > 0:
                        used.add(value)
            for effect in element.iter("effect"):
                name = effect.attrs.get("name") or effect.attrs.get("id")
                if name:
                    track.plugins.append(str(name))
            project.tracks.append(track)
        elif element.tag == "labeltrack":
            project.tracks.append(DawTrack(str(element.attrs.get("name") or "Labels"), "labels"))
            for label in element.iter("label"):
                start, finish = _num(label, "t"), _num(label, "t1")
                project.markers.append((start, str(label.attrs.get("title") or ""),
                                        finish if finish is not None and start is not None and finish > start else None))
        elif element.tag == "notetrack":
            project.tracks.append(DawTrack(str(element.attrs.get("name") or "Note track"), "midi"))
        elif element.tag == "timetrack":
            continue
    for effect in top.children:
        if effect.tag == "effects":                        # master realtime effects (Audacity 3.2+)
            project.details["master effects"] = ", ".join(str(e.attrs.get("id") or e.attrs.get("name"))
                                                          for e in effect.iter("effect"))[:200]
    project.markers.sort(key=lambda m: m[0] or 0)
    project.length = end or None
    if used:
        missing = sorted(used - blocks) if block_check else []
        status = "inside"
        if missing:
            status = "missing"
            project.warnings.append(f"{len(missing)} audio block(s) used by the clips are missing from the file "
                                    "(a damaged project)")
        project.media.append(Media(f"{len(used)} audio blocks stored in the project", status))
    return project
