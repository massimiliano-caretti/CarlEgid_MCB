"""Describers of uploaded media files: 3D meshes, MIDI, scores, graphics, musician files and audio."""

import asyncio
from pathlib import Path

from engine.core.service_views import ConversationStorage

from engine.api.routes.files.describers.common import MAX_DESCRIBED_3D_BYTES, logger


async def describe_3d_upload(services: ConversationStorage, info: dict) -> dict:
    """
    A 3D file (STL, OBJ, 3MF, glTF, G-code, .blend...) gets a one-line description saved with it (format, parts, size,
    watertight), which the model reads next to the attachment (model3d.describe_attachments). Other files: unchanged.
    """
    from engine.formats.mesh3d.readers import is_3d_file, short_description

    settings = getattr(services.settings, "model3d", None)
    path = Path(info["path"])
    if not getattr(settings, "describe_attachments", False) or not is_3d_file(path):
        return info
    if path.stat().st_size > MAX_DESCRIBED_3D_BYTES:     # a huge model would hold the upload answer: inspect_file reads it
        return info
    try:
        description = await asyncio.to_thread(short_description, path)
    except Exception as exc:                      # a damaged upload keeps no description, as before
        logger.info("3D attachment not described: %s", exc)
        return info
    services.files.set_description(info["id"], description)
    return services.files.get(info["id"]) or info


async def describe_midi_upload(services: ConversationStorage, info: dict) -> dict:
    """
    A MIDI file (.mid, .midi, .kar) gets a one-line description saved with it (tracks, length, tempo, notes,
    instruments), which the model reads next to the attachment (midi.describe_attachments). Other files: unchanged.
    """
    from engine.formats.midi.analysis import short_description
    from engine.tools.media.midi import is_midi_file, midi_settings, read_limited

    settings = midi_settings(services.settings)
    path = Path(info["path"])
    if not settings.describe_attachments or not is_midi_file(path):
        return info
    try:
        description = await asyncio.to_thread(lambda: short_description(read_limited(path, settings)))
    except Exception as exc:                      # a damaged or oversized upload keeps no description
        logger.info("MIDI attachment not described: %s", exc)
        return info
    services.files.set_description(info["id"], description)
    return services.files.get(info["id"]) or info


async def describe_score_upload(services: ConversationStorage, info: dict) -> dict:
    """
    A sheet-music file (MusicXML .musicxml / .mxl / .xml, ABC, MuseScore .mscz / .mscx) gets a one-line description
    saved with it (format, title, parts, measures, key, time, tempo, length), read by the model next to the attachment
    (notation.describe_attachments). Other files: unchanged.
    """
    from engine.formats.notation import is_score_file
    from engine.formats.notation.describe import short_description
    from engine.tools.media.notation import notation_settings, read_score_file

    path = Path(info["path"])
    if not notation_settings(services.settings).describe_attachments or not is_score_file(path):
        return info
    try:
        description = await asyncio.to_thread(lambda: short_description(read_score_file(path, services.settings)))
    except Exception as exc:                      # a damaged or refused upload keeps no description
        logger.info("Score attachment not described: %s", exc)
        return info
    services.files.set_description(info["id"], description)
    return services.files.get(info["id"]) or info


async def describe_graphic_upload(services: ConversationStorage, info: dict) -> dict:
    """
    A graphics file (SVG, Krita / OpenRaster / GIMP, font, palette, icon, GIF / APNG / animated WebP, TIFF, Lottie,
    .ai / EPS, JPEG XL) gets a one-line description saved with it (size, layers, glyphs, colours, frames), read by the
    model next to the attachment (graphics.describe_attachments). Other files: unchanged.
    """
    from engine.formats.graphics import is_graphic_file
    from engine.formats.graphics.formats import short_description

    settings = getattr(services.settings, "graphics", None)
    path = Path(info["path"])
    if not getattr(settings, "describe_attachments", False) or path.stat().st_size > MAX_DESCRIBED_3D_BYTES \
            or not is_graphic_file(path) or info.get("description"):
        return info
    try:
        description = await asyncio.to_thread(short_description, path)
    except Exception as exc:                      # a damaged or refused upload keeps no description
        logger.info("Graphics attachment not described: %s", exc)
        return info
    services.files.set_description(info["id"], description)
    return services.files.get(info["id"]) or info


async def describe_musicfile_upload(services: ConversationStorage, info: dict) -> dict:
    """
    A chord sheet (ChordPro), a tablature (Guitar Pro 3-7, ASCII tab) or a DAW project (Reaper, Ardour, Audacity,
    LMMS, Hydrogen, Ableton Live) gets a one-line description saved with it (musicfiles.describe_attachments).
    Other files: unchanged. It runs last: a GP6 .gpx or an Audacity .aup3 replaces what the GPS / SQLite readers said.
    """
    from engine.formats.musician_files import is_music_file
    from engine.tools.media.musician_files import musicfiles_settings, short_description

    path = Path(info["path"])
    if not musicfiles_settings(services.settings).describe_attachments or not is_music_file(path):
        return info
    try:
        description = await asyncio.to_thread(short_description, path, services.settings)
    except Exception as exc:                      # a damaged or refused upload keeps no description
        logger.info("Musicians' file attachment not described: %s", exc)
        return info
    if description:
        services.files.set_description(info["id"], description)
    return services.files.get(info["id"]) or info


async def describe_audio_upload(services: ConversationStorage, info: dict) -> dict:
    """
    A playlist / cue sheet / tracker module (audio.describe_attachments) and, with audio.describe_audio_uploads, an
    audio file get a one-line description saved with it (format, length, artist - title, entries...). Other files
    (and audio files with the default settings, so transcription turns keep their prompt): unchanged.
    """
    from engine.formats.audio import audio_family
    from engine.tools.media.audio import audio_settings, short_description

    settings = audio_settings(services.settings)
    path = Path(info["path"])
    family = audio_family(path)
    if family is None or not settings.describe_attachments or (family == "audio" and not settings.describe_audio_uploads):
        return info
    if path.stat().st_size > int(settings.max_file_mb) * 1024 * 1024:
        return info
    try:
        description = await asyncio.to_thread(short_description, path, settings)
    except Exception as exc:                      # a damaged or refused upload keeps no description
        logger.info("Audio attachment not described: %s", exc)
        return info
    services.files.set_description(info["id"], description)
    return services.files.get(info["id"]) or info
