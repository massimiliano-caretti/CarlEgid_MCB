"""Reading the stream information and tags of an audio file: mutagen when present, CarlEgid's parsers otherwise."""

from __future__ import annotations

from pathlib import Path

from engine.formats.audio import DAMAGE_ERRORS, AudioError

from engine.formats.audio.tags.common import AudioInfo, MAX_READ_BYTES


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------

def read_audio_info(path: Path, backend: str = "auto") -> AudioInfo:
    path = Path(path)
    if not path.is_file():
        raise AudioError(f"file not found: {path}")
    from engine.formats.audio import tags       # mutagen_available looked up on the package, where it is replaced
    if backend == "auto" and tags.mutagen_available():
        try:
            return _read_mutagen(path)
        except AudioError as exc:
            info = _read_pure_safe(path)
            info.notes.append(f"mutagen did not read it ({exc}): read by CarlEgid's own parser")
            return info
    return _read_pure_safe(path)


def _read_pure_safe(path: Path) -> AudioInfo:
    try:
        return _read_pure(path)
    except AudioError:
        raise
    except DAMAGE_ERRORS as exc:
        raise AudioError(f"damaged audio file ({type(exc).__name__}: {exc})") from exc
    except OSError as exc:
        raise AudioError(str(exc)) from exc


def _read_pure(path: Path) -> AudioInfo:
    from engine.formats.audio import id3

    suffix = path.suffix.lower()
    size = path.stat().st_size
    with open(path, "rb") as handle:
        head = handle.read(16)
        handle.seek(0)
        if head[:4] == b"fLaC" or (suffix == ".flac"):
            return _pure_flac(path, handle.read(MAX_READ_BYTES))
        if head[:4] == b"OggS":
            return _pure_ogg(path, handle, size)
        if head[:4] in (b"RIFF", b"RF64", b"FORM"):
            return _pure_riff(path, handle, size)
        if head[4:8] == b"ftyp":
            return _pure_mp4(path, handle, size)
        if suffix in (".mp3", ".mp2") or head[:3] == b"ID3" or (len(head) > 1 and head[0] == 0xFF
                                                                    and head[1] & 0xE0 == 0xE0):
            return _pure_mpeg(path, handle, size, id3)
    raise AudioError(f"{path.suffix or 'this'} audio files are read only through mutagen (not installed) "
                     "or described by ffmpeg")


def _pure_mpeg(path: Path, handle, size: int, id3) -> AudioInfo:
    from engine.formats.audio.mpeg import SCAN_BYTES, mpeg_info

    head = handle.read(10)
    tag_size = id3.tag_size_at(head)
    handle.seek(0)
    data = handle.read(min(size, tag_size + SCAN_BYTES, MAX_READ_BYTES + SCAN_BYTES))
    tail = b""
    if size >= 128:
        handle.seek(size - 128)
        tail = handle.read(128)
    info = AudioInfo(path, "MP3")
    tags: dict[str, list[str]] = {}
    if tag_size:
        tag = id3.parse_tag(data[:tag_size])
        tags, info.pictures = id3.common_tags(tag)
        info.tag_formats.append(f"ID3v2.{tag.version}")
        info.notes += tag.notes
    v1 = id3.parse_v1(tail)
    if v1:
        info.tag_formats.append("ID3v1")
        for key, values in v1.items():
            tags.setdefault(key, values)
    info.tags = tags
    audio_bytes = size - tag_size - (128 if v1 else 0)
    stream = mpeg_info(data, tag_size, audio_bytes)
    info.format = "MP3" if stream.layer == 3 else f"MPEG-{stream.version} layer {stream.layer}"
    info.codec = f"MPEG-{stream.version} layer {stream.layer}" + (" VBR" if stream.vbr else "")
    info.sample_rate, info.channels = stream.sample_rate, stream.channels
    info.bitrate_kbps, info.duration_s, info.estimated = stream.bitrate_kbps, stream.duration_s, stream.estimated
    return info


def _pure_flac(path: Path, data: bytes) -> AudioInfo:
    from engine.formats.audio.flac import parse_flac, vorbis_common

    flac = parse_flac(data)
    info = AudioInfo(path, "FLAC", "FLAC", flac.duration_s, flac.sample_rate, flac.channels, flac.bits)
    info.tags = vorbis_common(flac.comment)
    info.pictures = list(flac.pictures)
    if flac.comment is not None:
        info.tag_formats.append("Vorbis comments")
    info.notes += flac.notes
    if info.duration_s:
        info.bitrate_kbps = int(path.stat().st_size * 8 / info.duration_s / 1000)
    return info


def _pure_ogg(path: Path, handle, size: int) -> AudioInfo:
    import base64

    from engine.formats.audio.flac import parse_picture, vorbis_common
    from engine.formats.audio.ogg import MAX_HEADER_BYTES, TAIL_BYTES, parse_ogg

    head = handle.read(min(size, MAX_HEADER_BYTES + 65536))
    handle.seek(max(0, size - TAIL_BYTES))
    tail = handle.read(TAIL_BYTES)
    ogg = parse_ogg(head, tail, size)
    name = {"Vorbis": "Ogg Vorbis", "Opus": "Opus", "Speex": "Ogg Speex", "FLAC": "Ogg FLAC"}[ogg.codec]
    info = AudioInfo(path, name, ogg.codec, ogg.duration_s, ogg.sample_rate, ogg.channels, 0, ogg.bitrate_kbps)
    info.tags = vorbis_common(ogg.comment)
    if ogg.comment is not None:
        info.tag_formats.append("Vorbis comments")
        for key, value in ogg.comment.fields:
            if key == "METADATA_BLOCK_PICTURE":
                try:
                    info.pictures.append(parse_picture(base64.b64decode(value)))
                except (ValueError, AudioError):
                    info.notes.append("a damaged cover picture was skipped")
    info.notes += ogg.notes
    return info


def _pure_riff(path: Path, handle, size: int) -> AudioInfo:
    from engine.formats.audio import id3
    from engine.formats.audio.binary import FileBytes
    from engine.formats.audio.riff import parse_riff

    source = FileBytes(handle, size)
    riff = parse_riff(source, size)
    info = AudioInfo(path, "WAV" if riff.container in ("WAV", "RF64") else riff.container, riff.encoding,
                     riff.duration_s, int(riff.sample_rate), riff.channels, riff.bits)
    if riff.container == "RF64":
        info.format = "WAV (RF64)"
    tags = dict(riff.texts)
    if riff.texts:
        info.tag_formats.append("RIFF INFO" if info.format.startswith("WAV") else "AIFF texts")
    if riff.id3_chunk is not None:
        raw = source[riff.id3_chunk.offset + 8:riff.id3_chunk.offset + 8 + riff.id3_chunk.size]
        try:
            tag = id3.parse_tag(raw)
            id3_tags, info.pictures = id3.common_tags(tag)
            tags.update(id3_tags)                                # the ID3 tag wins over the INFO texts
            info.tag_formats.append(f"ID3v2.{tag.version}")
        except AudioError as exc:
            info.notes.append(f"id3 chunk not readable: {exc}")
    info.tags = tags
    if info.duration_s:
        info.bitrate_kbps = int(riff.data_size * 8 / info.duration_s / 1000)
    return info


def _pure_mp4(path: Path, handle, size: int) -> AudioInfo:
    from engine.formats.audio.mp4 import parse_mp4

    mp4 = parse_mp4(handle, size)
    codec = {"mp4a": "AAC", "alac": "ALAC", "ac-3": "AC-3", "ec-3": "E-AC-3", "Opus": "Opus", "fLaC": "FLAC"}.get(
        mp4.codec, mp4.codec)
    info = AudioInfo(path, "MP4 audio", codec, mp4.duration_s, mp4.sample_rate, mp4.channels)
    info.tags, info.pictures = mp4.tags, mp4.pictures
    if mp4.tags or mp4.pictures:
        info.tag_formats.append("iTunes (MP4)")
    if info.duration_s:
        info.bitrate_kbps = int(size * 8 / info.duration_s / 1000)
    return info


def _read_mutagen(path: Path) -> AudioInfo:
    import mutagen

    try:
        audio = mutagen.File(path)
    except Exception as exc:                      # mutagen raises its own error kinds for damaged files
        raise AudioError(f"{type(exc).__name__}: {exc}") from exc
    if audio is None:
        raise AudioError("format not recognised by mutagen")
    stream = audio.info
    kind = type(audio).__name__
    names = {"MP3": "MP3", "EasyMP3": "MP3", "FLAC": "FLAC", "OggVorbis": "Ogg Vorbis", "OggOpus": "Opus",
             "OggFLAC": "Ogg FLAC", "OggSpeex": "Ogg Speex", "MP4": "MP4 audio", "EasyMP4": "MP4 audio",
             "WAVE": "WAV", "AIFF": "AIFF", "ASF": "WMA / ASF", "MonkeysAudio": "Monkey's Audio",
             "WavPack": "WavPack", "AAC": "AAC (ADTS)"}
    info = AudioInfo(path, names.get(kind, kind), backend="mutagen")
    info.duration_s = float(getattr(stream, "length", 0) or 0) or None
    info.sample_rate = int(getattr(stream, "sample_rate", 0) or 0)
    info.channels = int(getattr(stream, "channels", 0) or 0)
    info.bits = int(getattr(stream, "bits_per_sample", 0) or 0)
    bitrate = int(getattr(stream, "bitrate", 0) or 0)
    info.bitrate_kbps = bitrate // 1000 if bitrate else None
    info.codec = str(getattr(stream, "codec_description", "") or getattr(stream, "codec", "") or "")
    if kind in ("MP3", "EasyMP3"):
        layer = getattr(stream, "layer", 3)
        info.codec = info.codec or f"MPEG-{getattr(stream, 'version', 1)} layer {layer}"
        if layer != 3:
            info.format = f"MPEG layer {layer}"
    elif kind in ("FLAC", "OggVorbis", "OggOpus", "OggFLAC", "OggSpeex"):
        info.codec = info.codec or {"FLAC": "FLAC", "OggVorbis": "Vorbis", "OggOpus": "Opus", "OggFLAC": "FLAC",
                                    "OggSpeex": "Speex"}[kind]
    if kind == "OggOpus" and not info.sample_rate:
        info.sample_rate = 48000                     # Opus always decodes at 48 kHz
    if kind in ("WAVE", "AIFF"):
        _riff_texts(path, info)                      # the INFO / NAME texts mutagen does not read
    tags = audio.tags
    if tags is None:
        return info
    from mutagen.id3 import ID3

    if isinstance(tags, ID3):
        _mutagen_id3(tags, info)
    elif kind in ("MP4", "EasyMP4"):
        _mutagen_mp4(tags, info)
    elif hasattr(tags, "keys") and kind in ("FLAC", "OggVorbis", "OggOpus", "OggFLAC", "OggSpeex"):
        _mutagen_vorbis(audio, tags, info)
    else:
        info.tag_formats.append(type(tags).__name__)
        for key in list(tags.keys())[:200]:
            values = tags[key]
            values = values if isinstance(values, list) else [values]
            info.tags[str(key)] = [str(v) for v in values if str(v)]
    if kind in ("MP3", "EasyMP3"):
        tail = _tail(path, 128)
        from engine.formats.audio import id3

        v1 = id3.parse_v1(tail)
        if v1:
            info.tag_formats.append("ID3v1")
            for key, values in v1.items():
                info.tags.setdefault(key, values)
    return info


def _riff_texts(path: Path, info: AudioInfo) -> None:
    from engine.formats.audio.binary import FileBytes
    from engine.formats.audio.riff import parse_riff

    try:
        size = path.stat().st_size
        with open(path, "rb") as handle:
            riff = parse_riff(FileBytes(handle, size), size)
    except (AudioError, OSError, *DAMAGE_ERRORS):
        return
    if riff.texts:
        info.tag_formats.append("RIFF INFO" if riff.container in ("WAV", "RF64") else "AIFF texts")
        for key, values in riff.texts.items():
            info.tags.setdefault(key, values)


def _tail(path: Path, count: int) -> bytes:
    size = path.stat().st_size
    if size < count:
        return b""
    with open(path, "rb") as handle:
        handle.seek(size - count)
        return handle.read(count)


def _mutagen_id3(tags, info: AudioInfo) -> None:
    from engine.formats.audio.id3 import TEXT_FRAMES, Picture

    riff_texts, info.tags = info.tags, {}             # the ID3 tag wins over the INFO texts of a WAV / AIFF
    info.tag_formats.append(f"ID3v2.{tags.version[1]}")
    reverse = {frame: key for key, frame in TEXT_FRAMES.items()}
    for frame in tags.values():
        frame_id = frame.FrameID
        if frame_id in reverse:
            texts = [str(t) for t in (frame.genres if frame_id == "TCON" else frame.text) if str(t)]
            info.tags.setdefault(reverse[frame_id], []).extend(texts)
        elif frame_id in ("TDRC", "TYER"):
            info.tags.setdefault("date", [str(frame.text[0])] if frame.text else [])
        elif frame_id == "COMM":
            if not frame.desc and frame.text:
                info.tags.setdefault("comment", []).extend(str(t) for t in frame.text)
        elif frame_id == "USLT":
            if frame.text:
                info.tags.setdefault("lyrics", []).append(str(frame.text))
        elif frame_id == "APIC":
            info.pictures.append(Picture(frame.mime, int(frame.type), str(frame.desc), bytes(frame.data)))
        elif frame_id == "TXXX":
            if frame.desc and frame.text:
                info.tags.setdefault(f"TXXX:{frame.desc}", []).extend(str(t) for t in frame.text)
        elif frame_id.startswith("T") and hasattr(frame, "text"):
            texts = [str(t) for t in frame.text if str(t)]
            if texts:
                info.tags.setdefault(frame_id, []).extend(texts)
    for key, values in riff_texts.items():
        info.tags.setdefault(key, values)
    info.tags = {key: values for key, values in info.tags.items() if values}


def _mutagen_vorbis(audio, tags, info: AudioInfo) -> None:
    import base64

    from engine.formats.audio.flac import VORBIS_KEYS
    from engine.formats.audio.id3 import Picture

    info.tag_formats.append("Vorbis comments")
    known = {name: key for key, names in VORBIS_KEYS.items() for name in names}
    for key, value in tags.items() if hasattr(tags, "items") else []:
        name = str(key).upper()
        if name == "METADATA_BLOCK_PICTURE":
            from mutagen.flac import Picture as FlacPicture

            for item in value if isinstance(value, list) else [value]:
                try:
                    picture = FlacPicture(base64.b64decode(item))
                    info.pictures.append(Picture(picture.mime, int(picture.type), picture.desc, bytes(picture.data)))
                except Exception:                       # a damaged cover is skipped
                    info.notes.append("a damaged cover picture was skipped")
            continue
        items = value if isinstance(value, list) else [value]
        texts = [str(item) for item in items if str(item)]
        if texts:
            info.tags.setdefault(known.get(name, name), []).extend(texts)
    for picture in getattr(audio, "pictures", []) or []:
        info.pictures.append(Picture(picture.mime, int(picture.type), picture.desc, bytes(picture.data)))


def _mutagen_mp4(tags, info: AudioInfo) -> None:
    from engine.formats.audio.id3 import Picture
    from engine.formats.audio.mp4 import ILST_KEYS

    info.tag_formats.append("iTunes (MP4)")
    keys = {name.decode("latin-1"): key for name, key in ILST_KEYS.items()}
    for key, values in tags.items():
        if key == "covr":
            for cover in values:
                mime = "image/png" if getattr(cover, "imageformat", 13) == 14 else "image/jpeg"
                info.pictures.append(Picture(mime, 3, "", bytes(cover)))
        elif key in ("trkn", "disk"):
            for number, total in values:
                info.tags.setdefault("tracknumber" if key == "trkn" else "discnumber", []).append(
                    f"{number}/{total}" if total else str(number))
        else:
            texts = []
            for value in values if isinstance(values, list) else [values]:
                texts.append(value.decode("utf-8", "replace") if isinstance(value, bytes) else str(value))
            texts = [t for t in texts if t]
            if texts:
                info.tags.setdefault(keys.get(key, key), []).extend(texts)
