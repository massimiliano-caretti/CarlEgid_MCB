"""Writing tag changes and a cover into an audio file: mutagen when present, CarlEgid's own writers otherwise."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from engine.formats.audio import DAMAGE_ERRORS, AudioError
from engine.formats.audio.id3 import COVER_TYPES
from engine.formats.common.budget import check_size

from engine.formats.audio.tags.common import (
    COMMON_KEYS, MAX_COVER_BYTES, MAX_PURE_WRITE_BYTES, image_mime, image_size, normal_key,
)


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

def normal_changes(changes: dict) -> dict[str, list[str] | None]:
    """The changes as common keys -> list of values (None / "" / [] = remove); unknown keys refused."""
    result: dict[str, list[str] | None] = {}
    for raw_key, value in (changes or {}).items():
        key = normal_key(raw_key)
        if key not in COMMON_KEYS:
            raise AudioError(f"unknown tag {raw_key!r}: use {', '.join(COMMON_KEYS)}")
        if value is None or value == "" or value == []:
            result[key] = None
        elif isinstance(value, (list, tuple)):
            result[key] = [str(v) for v in value if str(v).strip()]
        else:
            result[key] = [str(value)]
        if key in ("tracknumber", "discnumber") and result[key]:
            for item in result[key]:
                number, _, total = item.partition("/")
                if not number.strip().isdigit() or (total and not total.strip().isdigit()):
                    raise AudioError(f"{key} must be a number or number/total, not {item!r}")
    return result


def load_cover(path: Path) -> "object":
    """A cover image file as an id3.Picture (front cover); JPEG / PNG / GIF / WebP, at most MAX_COVER_BYTES."""
    from engine.formats.audio.id3 import Picture

    path = Path(path)
    if not path.is_file():
        raise AudioError(f"cover image not found: {path}")
    check_size(path, MAX_COVER_BYTES, AudioError, "the cover image is over 16 MB")
    data = path.read_bytes()
    return Picture(image_mime(data), 3, "", data)


def write_tags(path: Path, changes: dict[str, list[str] | None], cover=None, remove_cover: bool = False,
               backend: str = "auto") -> str:
    """
    Writes the tag changes into `path` (the caller decides which file that is). Returns the backend used.
    """
    path = Path(path)
    suffix = path.suffix.lower()
    from engine.formats.audio import tags       # mutagen_available looked up on the package, where it is replaced
    if backend == "auto" and tags.mutagen_available():
        _write_mutagen(path, changes, cover, remove_cover)
        return "mutagen"
    try:
        _write_pure(path, suffix, changes, cover, remove_cover)
    except AudioError:
        raise
    except DAMAGE_ERRORS as exc:
        raise AudioError(f"damaged audio file ({type(exc).__name__}: {exc})") from exc
    return "CarlEgid"


def _atomic_write(path: Path, data: bytes) -> None:
    """The new bytes replace the file in one rename (a crash never leaves it half-written)."""
    temporary = path.with_name(f".{path.name}.carlegid-tagging")
    try:
        temporary.write_bytes(data)
        try:
            shutil.copymode(path, temporary)          # the file keeps its permissions (a private 0600 file stays so)
        except OSError:
            pass
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def _write_pure(path: Path, suffix: str, changes, cover, remove_cover: bool) -> None:
    from engine.formats.audio import id3

    size = path.stat().st_size
    if size > MAX_PURE_WRITE_BYTES:
        raise AudioError("file too large for CarlEgid's own tag writer (install mutagen)")
    data = path.read_bytes()
    if data[:4] == b"fLaC" or suffix == ".flac":
        from engine.formats.audio.flac import edit_vorbis, parse_flac, rebuild_flac

        flac = parse_flac(data)
        comment = edit_vorbis(flac.comment, changes)
        pictures = None
        if cover is not None or remove_cover:
            pictures = [p for p in flac.pictures if not remove_cover and p.type not in COVER_TYPES]
            if cover is not None:
                pictures.append(cover)
        _atomic_write(path, rebuild_flac(data, flac, comment, pictures))
        return
    if data[:4] == b"OggS":
        from engine.formats.audio.flac import parse_vorbis_comment, edit_vorbis
        from engine.formats.audio.ogg import codec_of, header_packets, parse_page, rewrite_comment

        first = parse_page(data, 0)
        codec = codec_of(first.data[:first.lacing[0]] if first.lacing else b"")
        packets, _serial, _used, _end = header_packets(data, 2, page_end=False)
        skip = 7 if codec == "Vorbis" else 8
        comment = parse_vorbis_comment(packets[1][skip:]) if codec in ("Vorbis", "Opus") else None
        _atomic_write(path, rewrite_comment(data, edit_vorbis(comment, changes, remove_cover, cover)))
        return
    if data[:4] in (b"RIFF", b"RF64", b"FORM"):
        from engine.formats.audio.riff import parse_riff, rebuild

        riff = parse_riff(data, size)
        old = None
        if riff.id3_chunk is not None:
            try:
                old = id3.parse_tag(data[riff.id3_chunk.offset + 8:riff.id3_chunk.offset + 8 + riff.id3_chunk.size])
            except AudioError:
                old = None
        frames, version, _notes = id3.edit_frames(old, changes, cover, remove_cover)
        texts = {key: values for key, values in changes.items() if key in riff.texts}
        _atomic_write(path, rebuild(data, riff, id3.build_tag(frames, version), texts))
        return
    if data[4:8] == b"ftyp":
        raise AudioError("MP4 / M4A tags are written only through mutagen (not installed)")
    if suffix in (".mp3", ".mp2") or data[:3] == b"ID3":
        tag_size = id3.tag_size_at(data[:10])
        if tag_size > len(data):
            # data[tag_size:] would be empty: the rewritten file would hold the tag and no audio
            raise AudioError("the ID3 tag runs past the end of the file (damaged file): tags not written")
        old = id3.parse_tag(data[:tag_size]) if tag_size else None
        frames, version, _notes = id3.edit_frames(old, changes, cover, remove_cover)
        audio = data[tag_size:]
        if audio[-128:-125] == b"TAG":
            merged = id3.parse_v1(audio[-128:])
            for key, values in changes.items():
                merged[key] = values or []
            audio = audio[:-128] + id3.build_v1(merged, audio[-128:])
        _atomic_write(path, id3.build_tag(frames, version) + audio)
        return
    raise AudioError(f"{suffix or 'these'} files are tagged only through mutagen (not installed)")


def _write_mutagen(path: Path, changes, cover, remove_cover: bool) -> None:
    import mutagen

    try:
        audio = mutagen.File(path)
    except Exception as exc:
        raise AudioError(f"{type(exc).__name__}: {exc}") from exc
    if audio is None:
        raise AudioError("format not recognised by mutagen")
    kind = type(audio).__name__
    try:
        if kind in ("MP3", "WAVE", "AIFF", "TrueAudio", "EasyMP3"):
            _mutagen_write_id3(audio, changes, cover, remove_cover, kind)
        elif kind in ("FLAC", "OggVorbis", "OggOpus", "OggFLAC", "OggSpeex"):
            _mutagen_write_vorbis(audio, changes, cover, remove_cover, kind)
        elif kind == "MP4":
            _mutagen_write_mp4(audio, changes, cover, remove_cover)
        else:
            raise AudioError(f"tags of {kind} files are not edited by CarlEgid")
    except AudioError:
        raise
    except Exception as exc:                             # mutagen's own errors (damaged file, unsupported tag)
        raise AudioError(f"tags not written: {type(exc).__name__}: {exc}") from exc


def _mutagen_write_id3(audio, changes, cover, remove_cover: bool, kind: str) -> None:
    from mutagen import id3 as mid3

    from engine.formats.audio.id3 import TEXT_FRAMES

    if audio.tags is None:
        audio.add_tags()
    tags = audio.tags
    version = 3 if tags.version[1] == 3 else 4
    for key, values in changes.items():
        if key in TEXT_FRAMES:
            frame_id = TEXT_FRAMES[key]
            tags.delall(frame_id)
            if values:
                tags.add(getattr(mid3, frame_id)(encoding=3, text=values))
        elif key == "date":
            tags.delall("TDRC")
            tags.delall("TYER")
            if values:
                tags.add(mid3.TDRC(encoding=3, text=values[:1]))
        elif key == "comment":
            for frame in [f for f in tags.getall("COMM") if not f.desc]:
                tags.delall(frame.HashKey)
            if values:
                tags.add(mid3.COMM(encoding=3, lang="eng", desc="", text=values[:1]))
        elif key == "lyrics":
            tags.delall("USLT")
            if values:
                tags.add(mid3.USLT(encoding=3, lang="eng", desc="", text=values[0]))
    if remove_cover or cover is not None:
        for frame in list(tags.getall("APIC")):
            if remove_cover or frame.type in COVER_TYPES:
                tags.delall(frame.HashKey)
    if cover is not None:
        # mutagen keys pictures by description: a kept picture without one would be replaced by the new cover
        description = "front cover" if "APIC:" in tags else ""
        tags.add(mid3.APIC(encoding=3, mime=cover.mime, type=3, desc=description, data=cover.data))
    if kind in ("MP3", "EasyMP3"):
        audio.save(v1=1, v2_version=version)                 # ID3v1 updated only when the file has one
    else:
        audio.save(v2_version=version)


def _mutagen_write_vorbis(audio, changes, cover, remove_cover: bool, kind: str) -> None:
    import base64

    from mutagen.flac import Picture as FlacPicture

    from engine.formats.audio.flac import VORBIS_KEYS

    if audio.tags is None:
        audio.add_tags()
    for key, values in changes.items():
        for name in VORBIS_KEYS[key]:
            if name in audio.tags:
                del audio.tags[name]
        if values:
            audio.tags[VORBIS_KEYS[key][0]] = values
    picture = None
    if cover is not None:
        picture = FlacPicture()
        picture.type, picture.mime, picture.desc, picture.data = 3, cover.mime, "", cover.data
        width, height = image_size(cover.data)
        picture.width, picture.height, picture.depth = width, height, 24
    if kind == "FLAC":
        if remove_cover or picture is not None:
            kept = [p for p in audio.pictures if not remove_cover and p.type not in COVER_TYPES]
            audio.clear_pictures()
            for item in kept:
                audio.add_picture(item)
            if picture is not None:
                audio.add_picture(picture)
    elif remove_cover or picture is not None:
        if "METADATA_BLOCK_PICTURE" in audio.tags:
            del audio.tags["METADATA_BLOCK_PICTURE"]
        if picture is not None:
            audio.tags["METADATA_BLOCK_PICTURE"] = [base64.b64encode(picture.write()).decode("ascii")]
    audio.save()


def _mutagen_write_mp4(audio, changes, cover, remove_cover: bool) -> None:
    from mutagen.mp4 import MP4Cover

    from engine.formats.audio.mp4 import ILST_KEYS

    if audio.tags is None:
        audio.add_tags()
    names = {key: name.decode("latin-1") for name, key in ILST_KEYS.items()}
    for key, values in changes.items():
        if key in ("tracknumber", "discnumber"):
            atom = "trkn" if key == "tracknumber" else "disk"
            if atom in audio.tags:
                del audio.tags[atom]
            if values:
                number, _, total = values[0].partition("/")
                audio.tags[atom] = [(int(number), int(total or 0))]
            continue
        atom = names[key]
        if atom in audio.tags:
            del audio.tags[atom]
        if key == "genre" and "gnre" in audio.tags:
            del audio.tags["gnre"]
        if values:
            audio.tags[atom] = values
    if remove_cover or cover is not None:
        if "covr" in audio.tags:
            del audio.tags["covr"]
    if cover is not None:
        image_format = MP4Cover.FORMAT_PNG if cover.mime == "image/png" else MP4Cover.FORMAT_JPEG
        if cover.mime not in ("image/png", "image/jpeg"):
            raise AudioError("an M4A cover must be a JPEG or PNG image")
        audio.tags["covr"] = [MP4Cover(cover.data, imageformat=image_format)]
    audio.save()
