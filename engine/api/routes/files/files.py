"""
File routes: upload of attachments and download/viewing of the files.

The describers of the uploads live in describers/ (by kind of file); their names stay importable from here.
"""
# ruff: noqa: F401

import asyncio
import logging
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response

from engine.api.dependencies import current_user_id, get_access, get_services, owned_conversation, read_upload
from engine.api.network_limits import heavy_slot
from engine.security.auth.access_policy import Access
from engine.core.i18n import msg
from engine.formats.tabular import TabularError, query_table, read_table
from engine.app.container import EngineServices
from engine.api.contracts import media_jobs, records, typed
from engine.api.routes.files.describers import (
    MAX_DESCRIBED_3D_BYTES, cad_short_description, describe_3d_upload, describe_audio_upload, describe_cad_upload,
    describe_diagram_upload, describe_finance_upload, describe_fiscal_upload, describe_fritzing_upload,
    describe_geo_upload, describe_graphic_upload, describe_health_upload, describe_legal_upload,
    describe_legislation_upload, describe_medical_upload, describe_midi_upload, describe_musicfile_upload,
    describe_personal_upload, describe_science_upload, describe_score_upload, describe_signed_upload,
    describe_sqlite_upload,
)
from engine.core.service_views import ConversationStorage, SettingsView
from engine.storage.temporary_chat import cache_folder

router = APIRouter(prefix="/api/files", tags=["files"])
logger = logging.getLogger(__name__)

MAX_UPLOAD_BYTES = 500 * 1024 * 1024
MAX_VIEWER_3D_BYTES = 256 * 1024 * 1024         # conversion for the web 3D viewer (a few million triangles)
# Active documents (they may contain scripts): served in a sandbox without an origin, so they cannot use the engine APIs
ACTIVE_CONTENT_TYPES = {"text/html", "application/xhtml+xml", "image/svg+xml", "text/xml", "application/xml"}
# ...and, unless interface.html_preview_network is on, without the network: a generated page cannot load or send
# anything (an <img src="https://..."> carrying the chat's data out); its inline styles and data: images still show
SANDBOX_CSP = "sandbox"
OFFLINE_SANDBOX_CSP = ("sandbox; default-src 'none'; img-src data: blob:; media-src data: blob:; "
                       "style-src 'unsafe-inline' data:; font-src data:")


def preview_network(services: SettingsView) -> bool:
    """interface.html_preview_network: HTML previews may use the network (off by default)."""
    return bool(getattr(services.settings.interface, "html_preview_network", False))


def file_response(info: dict, disposition: str, network: bool = False) -> FileResponse:
    headers = {"X-Content-Type-Options": "nosniff"}
    if (info.get("mime") or "").split(";")[0] in ACTIVE_CONTENT_TYPES:
        headers["Content-Security-Policy"] = SANDBOX_CSP if network else OFFLINE_SANDBOX_CSP
    return FileResponse(info["path"], media_type=info["mime"], filename=info["name"],
                        content_disposition_type=disposition, headers=headers)


@router.post("/upload", **typed(records.StoredFile))
async def upload(conversation_id: str = Form(...), file: UploadFile = File(...),
                 user_id: str | None = Depends(current_user_id), services: ConversationStorage = Depends(get_services)):
    owned_conversation(services, conversation_id, user_id)
    data = await read_upload(file, MAX_UPLOAD_BYTES)
    info = services.files.save_bytes(conversation_id, file.filename or "file", data, origin="upload")
    for describe in upload_describers():
        info = await describe(services, info)
    return info


def upload_describers() -> list:
    """The one-line describers of uploaded files, in order (each returns `info` unchanged for files not its own)."""
    return [
        describe_3d_upload,
        describe_midi_upload,
        describe_geo_upload,
        describe_fritzing_upload,
        describe_score_upload,
        describe_sqlite_upload,
        describe_cad_upload,
        describe_personal_upload,
        describe_diagram_upload,
        describe_health_upload,
        describe_fiscal_upload,
        describe_finance_upload,
        describe_graphic_upload,
        describe_legislation_upload,
        describe_audio_upload,
        describe_medical_upload,
        describe_science_upload,
        describe_signed_upload,
        describe_legal_upload,
        describe_musicfile_upload,              # last: a .gpx / .aup3 replaces what the GPS / SQLite readers said
    ]


@router.get("/by-path")
async def download_by_path(path: str, user_id: str | None = Depends(current_user_id),
                           services: ConversationStorage = Depends(get_services)):
    """
    Serves a file given by path, but ONLY if it is registered in a chat of the user
    (no arbitrary access to the disk).
    """
    info = services.files.get_by_path(path, user_id, any_user=False) or services.files.get_by_path(path)
    if not info or not Path(info["path"]).exists():
        raise HTTPException(status_code=404, detail=msg("File not registered"))
    owned_conversation(services, info["conversation_id"], user_id)
    return file_response(info, "inline", preview_network(services))


@router.get("/{file_id}/model.glb")
async def model_as_glb(file_id: str, user_id: str | None = Depends(current_user_id),
                       access: Access = Depends(get_access), services: ConversationStorage = Depends(get_services)):
    """
    Any mesh file of a chat (STL, OBJ + MTL, PLY, OFF, 3MF, glTF, GLB) as one GLB for the web 3D viewer
    (interface/js/components/model3d_viewer.js): metres, Y up, named parts with their colours. A Sweet Home 3D home
    (.sh3d) too: walls with their door and window holes, room floors, the furniture's own models (engine/formats/cad/
    sh3d/scene3d.py), cached in data/cache/sh3d_glb by file, modification time and size. A molecule (.xyz, .pdb,
    .mol, .sdf, .mol2) as balls and sticks, sizes in Angstrom (engine/formats/mesh3d/molecule.py). Per user, like
    by-path: only the owner of the file's chat gets it (404 otherwise: we do not reveal that it exists).
    """
    from engine.formats.mesh3d.molecule import MoleculeError, is_molecule_file, molecule_glb_bytes
    from engine.formats.mesh3d.readers import MESH_SUFFIXES, MeshError, read_model
    from engine.formats.mesh3d.scene import model_glb_bytes

    info = services.files.get(file_id)
    if not info or not Path(info["path"]).is_file():
        raise HTTPException(status_code=404, detail=msg("File not found"))
    owned_conversation(services, info["conversation_id"], user_id)
    path = Path(info["path"])
    if path.suffix.lower() == ".sh3d":
        return await _home_as_glb(path, file_id, access, services)
    molecule = is_molecule_file(path)
    if path.suffix.lower() not in MESH_SUFFIXES and not molecule:
        raise HTTPException(status_code=400, detail=msg("Not a 3D mesh file"))
    if path.stat().st_size > MAX_VIEWER_3D_BYTES:
        raise HTTPException(status_code=413, detail=msg("File too large"))

    def convert() -> bytes:
        return molecule_glb_bytes(path) if molecule else model_glb_bytes(read_model(path), path.stem)

    try:
        async with heavy_slot(services.settings, access):          # network users: one conversion at a time
            data = await asyncio.to_thread(convert)
    except (MeshError, MoleculeError, ValueError, MemoryError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return Response(data, media_type="model/gltf-binary",
                    headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=60"})


async def _home_as_glb(path: Path, file_id: str, access: Access, services: ConversationStorage) -> Response:
    """A Sweet Home 3D home as GLB for the viewer (its own size budget: the reader caps every entry it opens)."""
    from engine.formats.cad.sh3d import MAX_FILE_BYTES, Sh3dError
    from engine.formats.cad.sh3d.scene3d import cached_home_glb

    if path.stat().st_size > MAX_FILE_BYTES:
        raise HTTPException(status_code=413, detail=msg("File too large"))
    info = services.files.get(file_id) or {}
    cache = cache_folder(services.settings.paths.data_dir, info.get("conversation_id"), "sh3d_glb")
    try:
        async with heavy_slot(services.settings, access):          # network users: one conversion at a time
            data = await asyncio.to_thread(cached_home_glb, path, cache, file_id)
    except (Sh3dError, ValueError, MemoryError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return Response(data, media_type="model/gltf-binary",
                    headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=60"})


@router.get("/{file_id}/midi.wav")
async def midi_as_wav(file_id: str, user_id: str | None = Depends(current_user_id),
                      access: Access = Depends(get_access), services: ConversationStorage = Depends(get_services)):
    """
    A MIDI file of a chat rendered to WAV for the web player ("Play" next to an uploaded or produced .mid): the
    built-in synthesizer, or fluidsynth + midi.soundfont when installed (in the task sandbox, network off). Per user,
    like model.glb: only the owner of the file's chat gets it (404 otherwise: we do not reveal that it exists).
    Renderings are cached in data/cache/midi by content and settings.
    """
    import hashlib
    import uuid

    from engine.formats.midi.smf import MidiError
    from engine.tools.media.midi import is_midi_file, midi_settings, read_limited, render_listening_wav

    info = services.files.get(file_id)
    if not info or not Path(info["path"]).is_file():
        raise HTTPException(status_code=404, detail=msg("File not found"))
    owned_conversation(services, info["conversation_id"], user_id)
    path = Path(info["path"])
    if not is_midi_file(path):
        raise HTTPException(status_code=400, detail=msg("Not a MIDI file"))
    settings = midi_settings(services.settings)
    if path.stat().st_size > int(settings.max_file_mb) * 1024 * 1024:
        raise HTTPException(status_code=413, detail=msg("File too large"))
    data = path.read_bytes()
    from engine.formats.midi.render import fluidsynth_setup

    # the renderer actually used (a SoundFont / fluidsynth found or installed later gives a new rendering)
    key = hashlib.sha256(data + repr((settings.sample_rate, settings.max_seconds, settings.soundfont, settings.fluidsynth,
                                      *map(str, fluidsynth_setup(settings)))).encode()).hexdigest()[:32]
    cache = cache_folder(services.settings.paths.data_dir, info["conversation_id"], "midi")    # a temporary chat's: its own
    target = cache / f"{key}.wav"

    def render() -> None:
        cache.mkdir(parents=True, exist_ok=True)
        midi = read_limited(path, settings)
        partial = cache / f"{key}.{uuid.uuid4().hex}.partial.wav"         # concurrent requests never share it
        try:
            render_listening_wav(midi, path, partial, settings, prefix=_fluidsynth_sandbox(services, settings, path, cache))
            partial.replace(target)
        finally:
            partial.unlink(missing_ok=True)

    if not target.is_file():
        try:
            async with heavy_slot(services.settings, access):      # network users: one rendering at a time
                await asyncio.to_thread(render)
        except (MidiError, ValueError, MemoryError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    return FileResponse(target, media_type="audio/wav", headers={"X-Content-Type-Options": "nosniff",
                                                                 "Cache-Control": "private, max-age=300"})


def _fluidsynth_sandbox(services: SettingsView, settings, midi_path: Path, cache: Path) -> list[str] | None:
    """The task sandbox around fluidsynth (only when it will run): network off, the inputs readable, the cache writable."""
    from engine.formats.midi.render import fluidsynth_setup
    from engine.sandbox.core import sandbox_prefix

    soundfont, program = fluidsynth_setup(settings)
    if not (soundfont and program):
        return None
    agent = services.settings.agent
    return sandbox_prefix(getattr(agent, "sandbox", "task"), cache, extra_writable=[cache], network=False, agent=agent,
                          readable=[midi_path, soundfont, Path(program).resolve().parent.parent])


@router.get("/{file_id}/table", **typed(media_jobs.TablePage))
async def file_table(file_id: str, offset: int = 0, limit: int = 100, sort: str | None = None, descending: bool = False,
                     search: str = "", sheet: str | None = None, user_id: str | None = Depends(current_user_id),
                     access: Access = Depends(get_access), services: ConversationStorage = Depends(get_services)):
    """
    One page of a tabular file (CSV, Excel, JSON) for the interactive table view: filtered, sorted, paged. Per user,
    like model.glb: only the owner of the file's chat gets it (404 otherwise: we do not reveal that it exists).
    """
    info = services.files.get(file_id)
    if not info or not Path(info["path"]).exists():
        raise HTTPException(status_code=404, detail=msg("File not found"))
    owned_conversation(services, info["conversation_id"], user_id)
    try:
        async with heavy_slot(services.settings, access):          # network users: one table read at a time
            table = await asyncio.to_thread(read_table, Path(info["path"]), sheet)
    except TabularError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc
    return query_table(table, offset, limit, sort, descending, search)


# Files by id stay reachable without headers (images in <img> tags cannot send them):
# the id is a random 128-bit value, so the link works as a secret link.
# preview=true: a PSD / camera RAW / EXR / HEIC file as a JPEG / PNG the browser can show (engine/formats/photos), with the
# same access rule as the file itself (an <img> cannot send headers either); other files: the file as it is.
@router.get("/{file_id}")
async def download(file_id: str, download: bool = False, preview: bool = False,
                   services: ConversationStorage = Depends(get_services)):
    info = services.files.get(file_id)
    if not info or not Path(info["path"]).exists():
        raise HTTPException(status_code=404, detail=msg("File not found"))
    if preview and not download:
        from engine.formats.photos import is_photo_file
        from engine.formats.photos.convert import browser_preview

        if is_photo_file(info["path"]):
            converted = await asyncio.to_thread(browser_preview, Path(info["path"]), cache_folder(
                services.settings.paths.data_dir, info.get("conversation_id"), "photos"))
            if converted is not None:          # not convertible (e.g. HEIC without a decoder): the file itself
                target, media = converted
                return FileResponse(target, media_type=media, headers={"X-Content-Type-Options": "nosniff",
                                                                       "Cache-Control": "private, max-age=300"})
    return file_response(info, "attachment" if download else "inline", preview_network(services))
