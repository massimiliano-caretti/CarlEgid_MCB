"""
Tools for files in special formats and compressed archives.

  - inspect_file     recognises the format and describes its content: archives, 3D models (STL, OBJ, PLY, 3MF, glTF,
                     G-code, .blend...: engine/formats/mesh3d), MATLAB, R, HDF5/AnnData, FASTA/FASTQ, BAM/SAM, VCF, GTF/BED,
                     mtx, tables, NumPy... (the data formats in the agent's environment through agent_helpers/file_inspector.py)
  - extract_archive  extracts every archive format some backend of this computer can read into the working folder

Archive formats and backends (tried in this order; a backend whose program or module is missing is skipped, a backend
that cannot read the file hands over to the next one):
  zip family     .zip .zipx .jar .war .ear .aar .whl .apk .xpi .epub .cbz .nupkg .vsix: Python's zipfile (deflate, bzip2,
                 lzma), then the 7z program, then bsdtar (other zipx methods: PPMd, zstd...)
  tar family     .tar and .tar.gz/.tgz .tar.bz2/.tbz2 .tar.xz/.txz .tar.lzma: Python's tarfile, then bsdtar;
                 .tar.zst: the zstandard module or the zstd program (a decompressed stream read by tarfile), then bsdtar;
                 .tar.lz4: the lz4 module or program; .tar.Z: uncompress or gzip; .tar.lz: lzip; then bsdtar
  single files   .gz .bz2 .xz .lzma (Python), .zst (zstandard module / zstd), .lz4 (lz4 module / lz4), .Z (uncompress / gzip),
                 .lz (lzip): one member, the name without the suffix
  7z             the 7z / 7za / 7zr program, the py7zr module (only if installed), bsdtar
  rar            unrar, unar (lsar), 7z, bsdtar
  others         iso cab cpio deb ar rpm xar lha/lzh: bsdtar (libarchive), then 7z; arj wim dmg msi chm: 7z, then bsdtar
When no backend can open a format the error names the programs to install. archive_backends() lists what this
computer has (the doctor shows it: engine/maintenance/doctor.py).

Safe extraction (inspect_file, summarize_document and extract_archive all use it): the contents are listed first, then
extracted with protections against hostile archives:
  - zip-slip: absolute paths, ".." components and drive letters are refused; every target must stay inside the
    destination folder;
  - links: symbolic and hard links (and devices / fifos) are never created (excluded from the programs' extraction,
    dropped from what they wrote);
  - bombs: limits on the number of members, on the declared AND the really written bytes (per member and in total)
    and on the compression ratio. Python backends count every byte they write; programs extract into a staging
    folder watched while they run (killed beyond the limits or the time), then only regular files are moved into the
    destination.
A safety refusal (ArchiveUnsafe) stops at once: it never falls back to another backend.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import tempfile
from pathlib import Path

from engine.core.i18n import msg
from engine.core.platform.program_paths import which
from engine.tools.framework.base import Tool, ToolContext, ToolResult, resolve_target, truncate
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.files.files import sensitive_target
from engine.formats.common.budget import ArchiveError, ArchiveMember, ArchiveUnsafe, check_listing
from engine.formats.common.budget import member_target  # noqa: F401  (re-exported: the old import path)
# The safe extractor's parts (formats and limits, programs, backends): every name re-exported from the old path
from engine.tools.files.archive_formats import (  # noqa: F401
    DEFAULT_LIMITS, FORMAT_SUFFIXES, MAGIC, SKIPPED_MEMBER_PARTS, ArchiveFormat, ArchiveLimits, ExtractionReport,
    _Budget, _formats, _is_root_entry, _skippable, archive_format, archive_stem, is_compressed_file, is_safe_archive)
from engine.tools.files import archive_programs
from engine.tools.files.archive_programs import (  # noqa: F401
    DECOMPRESSORS, LISTING_TIMEOUT_S, PROGRAM_ENV, SEVEN_ZIP_TIMEOUT_S, WATCH_INTERVAL_S, _close_stream, _Decompressor,
    _kill, _module, _open_lz4_module, _open_zstd_module, _program, _program_decompressor, _ProgramStream, _run_listing,
    _run_watched, _staging_usage)
from engine.tools.files.archive_backends import (  # noqa: F401
    BSDTAR_FIRST, BSDTAR_LINE, INSTALL_HINTS, _Backend, _BsdtarBackend, _extract_member, _move_verified,
    _owner_writable, _parse_key_value_blocks, _ProgramBackend, _Py7zrBackend, _SevenZipBackend, _SingleBackend,
    _tar_kind, _TarBackend, _UnarBackend, _UnrarBackend, _ZipBackend, backends_for, failure_message,
    missing_backend_message)
from engine.core.service_views import SettingsView

HELPERS_DIR = Path(__file__).resolve().parents[2] / "sandbox" / "helpers"
# Statistical / scientific data files described by agent_helpers/pylib/carlegid_data.py (also importable by the
# agent's code: run_python and python_session have that folder on their path)
DATA_FILE_SUFFIXES = (".sav", ".zsav", ".por", ".dta", ".sas7bdat", ".xpt", ".mat", ".rds", ".rdata", ".rda",
                      # columnar and scientific arrays (carlegid_data -> carlegid_arrays.py in the agent's Python)
                      ".parquet", ".pq", ".feather", ".arrow", ".arrows", ".ipc", ".nc", ".nc3", ".nc4", ".cdf",
                      ".netcdf", ".h5", ".hdf5", ".he5", ".hdf")
MAX_DOCUMENTS_IN_ARCHIVE = 5          # summarize_document: documents read inside one archive


def _format_or_error(path: Path) -> ArchiveFormat:
    fmt = archive_format(path)
    if fmt is None:
        raise ArchiveError("archive format not recognised")
    return fmt


def list_archive(path: Path) -> list[ArchiveMember]:
    """Members of an archive (nothing is extracted), from the first backend that can read it."""
    fmt = _format_or_error(path)
    errors, skipped = [], []
    for backend in backends_for(fmt):
        if not backend.available():
            skipped.append(backend.name)
            continue
        try:
            return [m for m in backend.list(path) if not (m.kind == "dir" and _is_root_entry(m.name))]
        except ArchiveUnsafe:
            raise
        except ArchiveError as exc:
            errors.append(f"{backend.name}: {exc}")
    raise ArchiveError(failure_message(fmt, errors, skipped))


def safe_extract(path: Path, destination: Path, limits: ArchiveLimits = DEFAULT_LIMITS,
                 timeout_s: float = SEVEN_ZIP_TIMEOUT_S) -> ExtractionReport:
    """
    Extracts an archive into destination without ever writing outside it, without creating links or devices and
    within the size limits. Backends are tried in order; ArchiveUnsafe when the archive is hostile or too big,
    ArchiveError when no backend can read it (the message names what to install).
    """
    fmt = _format_or_error(path)
    destination.mkdir(parents=True, exist_ok=True)
    archive_bytes = path.stat().st_size
    errors: list[str] = []
    skipped: list[str] = []
    for backend in backends_for(fmt):
        if not backend.available():
            skipped.append(backend.name)
            continue
        report = ExtractionReport(backend=backend.name)
        try:
            members = [m for m in backend.list(path) if not (m.kind == "dir" and _is_root_entry(m.name))]
            check_listing(members, archive_bytes, limits)
            report.members = members
            budget = _Budget(limits, archive_bytes)
            backend.extract(path, members, destination, budget, report, timeout_s)
        except ArchiveUnsafe:
            raise
        except ArchiveError as exc:
            errors.append(f"{backend.name}: {exc}")
            continue
        report.total_bytes = budget.total
        return report
    raise ArchiveError(failure_message(fmt, errors, skipped))


def limited_extract(path: Path, destination: Path, timeout_s: float,
                    limits: ArchiveLimits = DEFAULT_LIMITS) -> ExtractionReport:
    """safe_extract with the caller's time limit (kept for the callers of the first version)."""
    return safe_extract(path, destination, limits, timeout_s)


def archive_backends() -> list[dict]:
    """Every archive backend and whether this computer has it (the doctor's check, the error messages)."""
    rows = [
        ("python zipfile / tarfile / gzip / bz2 / lzma", True, "zip, jar, whl, apk, epub, tar, tar.gz/bz2/xz, gz, bz2, xz, lzma", ""),
        ("7z", bool(_program("7z", "7za", "7zr")), "7z, zip (all methods), rar, iso, cab, rpm, deb, wim, dmg, msi, arj, lzh", "p7zip-full / 7zip"),
        ("bsdtar", bool(which("bsdtar")), "7z, rar, iso, cab, cpio, ar/deb, rpm, xar, lha, tar.zst/lz4", "libarchive-tools"),
        ("unrar", bool(which("unrar")), "rar", "unrar"),
        ("unar", bool(which("unar") and which("lsar")), "rar, 7z, many legacy formats", "unar"),
        ("py7zr module", archive_programs._module("py7zr"), "7z", "pip: py7zr (optional)"),
        ("zstandard module", archive_programs._module("zstandard"), "zst, tar.zst", "pip: zstandard (optional)"),
        ("zstd", bool(which("zstd")), "zst, tar.zst", "zstd"),
        ("lz4 module", archive_programs._module("lz4"), "lz4, tar.lz4", "pip: lz4 (optional)"),
        ("lz4", bool(which("lz4")), "lz4, tar.lz4", "lz4"),
        ("uncompress / gzip", bool(_program("uncompress", "gzip")), "Z, tar.Z", "gzip"),
        ("lzip", bool(which("lzip")), "lz, tar.lz", "lzip"),
    ]
    return [{"name": name, "available": available, "formats": formats, "install": install}
            for name, available, formats, install in rows]


# --------------------------------------------------------------------------- #
# Listing text and the temporary extraction used by inspect_file / summarize_document
# --------------------------------------------------------------------------- #

def archive_listing_text(path: Path, members: list[ArchiveMember], limit: int = 100) -> str:
    files = [m for m in members if m.kind == "file"]
    total = sum(m.size for m in files)
    lines = [f"ARCHIVE: {path.name} - {len(files)} files, {total:,} bytes uncompressed"]
    for member in members[:limit]:
        if member.kind == "dir":
            continue
        note = "" if member.kind == "file" else f" [{member.kind}: not extracted]"
        lines.append(f"- {member.name} ({member.size:,} bytes){note}")
    if len(members) > limit:
        lines.append(f"... and {len(members) - limit} more members")
    return "\n".join(lines)


def inner_files(report: ExtractionReport, suffixes: set[str] | None = None, limit: int = 5) -> list[Path]:
    """Files worth analysing inside an extracted archive (hidden files skipped), the first `limit` by path."""
    chosen = [f for f in sorted(report.files) if not any(part.startswith(".") for part in f.parts[-3:])
              and (suffixes is None or f.suffix.lower() in suffixes)]
    return chosen[:limit]


async def open_archive(path: Path, workspace: Path, timeout_s: float = SEVEN_ZIP_TIMEOUT_S
                       ) -> tuple[list[ArchiveMember], ExtractionReport, Path]:
    """Lists and safely extracts an archive into a new temporary folder of the chat (the caller deletes it)."""
    temp_root = workspace / "scripts"
    temp_root.mkdir(parents=True, exist_ok=True)
    destination = Path(tempfile.mkdtemp(prefix="archive_", dir=temp_root))
    try:
        report = await asyncio.to_thread(safe_extract, path, destination, DEFAULT_LIMITS, timeout_s)
    except BaseException:
        shutil.rmtree(destination, ignore_errors=True)
        raise
    return report.members, report, destination


async def summarize_archive(path: Path, context: ToolContext, read_document) -> ToolResult:
    """
    summarize_document on an archive: safe extraction into a temporary folder, then read_document(inner path)
    on the first readable documents inside (each summarised in full), temporary folder deleted at the end.
    A single compressed file (report.pdf.gz) is the same with one member.
    """
    from engine.knowledge.loaders.documents import SUPPORTED_EXTENSIONS

    await context.status(msg("Opening the archive {name}", name=path.name))
    try:
        members, report, destination = await open_archive(path, context.workspace)
    except ArchiveError as exc:
        return ToolResult.failure(f"archive not opened: {exc}")
    try:
        documents = inner_files(report, set(SUPPORTED_EXTENSIONS), limit=MAX_DOCUMENTS_IN_ARCHIVE)
        parts = [archive_listing_text(path, members, limit=40)]
        if report.skipped:
            parts.append("Not extracted (safety): " + "; ".join(report.skipped[:10]))
        if not documents:
            parts.append("No readable document inside (PDF, Word, slides, text...): use inspect_file for data files.")
        ok = True
        for document in documents:
            result = await read_document(document)
            ok = ok and result.ok
            parts.append(f"## {document.relative_to(destination)}\n{result.output}")
        readable = [f for f in report.files if f.suffix.lower() in set(SUPPORTED_EXTENSIONS)]
        if len(readable) > len(documents):
            parts.append(f"({len(readable) - len(documents)} more documents not read: extract the archive with "
                         "extract_archive and summarise them one by one.)")
        return ToolResult("\n\n".join(parts), ok=ok or len(documents) > 1)
    finally:
        shutil.rmtree(destination, ignore_errors=True)


# Single compressed files that the inspector helper reads by itself (fastq.gz, vcf.gz, csv.zst...)
HELPER_CODECS = {"gz", "bz2", "xz", "zst"}


class InspectFileTool(Tool):
    name = "inspect_file"
    read_only = True
    path_scope = "file_read"                        # a relative path starts from the open project, as in read_file
    reads_external_files = True             # its result holds the file's text: fenced when the file came from outside
    group = "files"
    description = (
        "Recognises a file's format and describes its structure and content, read-only: archives (listed, first "
        "files inspected), 3D models, statistical and scientific data (SPSS, Stata, SAS, MATLAB, HDF5, Parquet, "
        "NetCDF, FASTA, BAM, VCF, FITS...), tables, SQLite, MIDI, audio, photos/RAW, CAD/Gerber, geodata, DICOM, "
        ".p7m, mail/calendar/contacts, e-invoices, bank files. Before processing unknown data; text: read_file; "
        "documents: summarize_document. In Python: import carlegid_data; df = carlegid_data.load(path)."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "File"},
            "max_lines": {"type": "integer", "default": 30, "description": "Preview lines/records"},
        },
        "required": ["path"],
    }
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return sensitive_target(self, arguments, context)

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.formats.mesh3d.readers import is_3d_file
        from engine.tools.media.midi import inspect_midi, is_midi_file
        from engine.tools.media.model3d import inspect_3d

        raw = str(arguments.get("path") or "").strip()
        if not raw:
            return ToolResult.failure("missing path")
        path = resolve_target(raw, self.path_base(context))         # the same path the permission checks saw
        if not path.is_file():
            return ToolResult.failure(f"file not found: {path}")
        await context.status(msg("Inspecting {name}", name=path.name))
        if is_3d_file(path):
            return await inspect_3d(path, context)
        if is_midi_file(path):
            return await inspect_midi(path, context)
        from engine.formats.scientific_files import is_science_file
        if is_science_file(path):
            # sequences, alignments, variants, features, single-cell, structures, FITS, infrared spectra, whole-slide
            # images: read in the engine with bounded scans and previews (before the vCard .vcf, the Garmin .fit,
            # the TIFF pages and the compressed-file paths, which the content checks tell apart)
            from engine.tools.formats.scientific_files import inspect_science
            return await inspect_science(path, context)
        from engine.formats.fiscal import is_fiscal_file
        if is_fiscal_file(path):
            # Italian tax files: FatturaPA (.xml, .xml.p7m, zip of invoices), SdI receipts, LIPE, receipts, AdE supplies
            from engine.tools.formats.fiscal import inspect_fiscal
            return await inspect_fiscal(path, context)
        from engine.formats.musician_files import is_music_file
        if is_music_file(path):
            # chord sheets (ChordPro), tablatures (Guitar Pro 3-7, ASCII), DAW projects: before the GPS .gpx and
            # SQLite (.aup3) checks, which would claim them
            from engine.tools.media.musician_files import inspect_music_file
            return await inspect_music_file(path, context)
        from engine.formats.fritzing import is_fritzing_file
        if is_fritzing_file(path):
            # Fritzing sketches and parts (a .fzz / .fzpz is a zip): parts list, netlist per view, connection diagram
            from engine.tools.formats.fritzing import inspect_fritzing
            return await inspect_fritzing(path, context)
        from engine.tools.formats.geodata import inspect_geo, is_geo_input
        if is_geo_input(path):
            # GeoJSON / GPX / KML / KMZ / Shapefile / FIT / TCX: features, tracks, activities, bbox, map and charts
            return await inspect_geo(path, context)
        from engine.formats.notation import is_score_file
        if is_score_file(path):
            # sheet music (MusicXML / .mxl, ABC, MuseScore): parts, key, time, measures, notes, a piano roll
            from engine.tools.media.notation import inspect_score
            return await inspect_score(path, context)
        from engine.formats.sqlite import is_sqlite_file
        if is_sqlite_file(path):
            # SQLite (any extension: .db, .sqlite, .gpkg...): opened read-only and bounded in the engine
            from engine.tools.files.sqlite import inspect_sqlite
            return await inspect_sqlite(path, context)
        from engine.formats.photos import is_photo_file
        if is_photo_file(path):
            # PSD layers, camera RAW EXIF + embedded preview, EXR channels, HEIF structure, with a preview image
            from engine.tools.media.photos import inspect_photo
            return await inspect_photo(path, context)
        from engine.formats.cad import is_cad_file
        if is_cad_file(path):
            # KiCad files, Gerber layers, Excellon drill files: parsed (components, nets, layers, size) + a preview
            from engine.tools.formats.cad import inspect_cad
            return await inspect_cad(path, context)
        from engine.formats.signatures import is_signature_file
        from engine.formats.signatures.pec import is_pec_file
        if is_signature_file(path) or is_pec_file(path):
            # signed files and time-stamps (.p7m/.p7s/.tsd/.m7m/.tsr), PEC messages: verified, signers, content
            from engine.tools.formats.signatures import inspect_signed
            return await inspect_signed(path, context)
        from engine.formats.pim import is_personal_file
        if is_personal_file(path):
            # mail archives (.mbox, .pst through readpst), calendars (.ics), contacts (.vcf vCard): engine/formats/pim
            from engine.tools.formats.pim import inspect_personal
            return await inspect_personal(path, context)
        from engine.formats.diagrams import is_diagram_file
        if is_diagram_file(path):
            # draw.io / Mermaid / PlantUML / Graphviz (and .drawio.svg / .drawio.png): nodes, edges, groups, a preview
            from engine.tools.media.diagrams import inspect_diagram
            return await inspect_diagram(path, context)
        from engine.formats.medical_imaging import is_medical_file
        if is_medical_file(path):
            # DICOM (a file with its series, a DICOMDIR), NIfTI / NRRD / MetaImage / Analyze: metadata without the
            # patient's identifiers, three planes, the slice viewer (an Analyze .img before the disk images)
            from engine.tools.formats.medical_imaging import inspect_medical
            return await inspect_medical(path, context)
        from engine.formats.health import is_health_file
        if is_health_file(path):
            # biosignals (EDF/BDF, WFDB, aECG) and records (HL7 v2, FHIR): described locally; identifiers masked, chat marked
            from engine.tools.formats.health import inspect_health
            return await inspect_health(path, context)
        from engine.formats.finance import is_finance_file
        if is_finance_file(path):
            # XBRL / iXBRL statements, bank files (CBI, camt, pain, MT940, OFX, QIF), SAF-T: read and checked
            from engine.tools.formats.finance import inspect_finance
            return await inspect_finance(path, context)
        from engine.formats.graphics import is_graphic_file
        if is_graphic_file(path):
            # SVG, Krita / OpenRaster / GIMP, fonts, palettes, icons, animations, TIFF pages, Lottie, .ai / EPS, JPEG XL
            # (.kra / .ora / .lottie are zips: read as what they are, before the archive path)
            from engine.tools.media.graphics import inspect_graphic
            return await inspect_graphic(path, context)
        from engine.formats.legislation import is_legislation_file
        if is_legislation_file(path):
            # Akoma Ntoso / Normattiva (NIR) XML: articles, paragraphs, points, references, versions
            from engine.tools.formats.legislation import inspect_legislation
            return await inspect_legislation(path, context)
        from engine.formats.audio import audio_family
        if audio_family(path):
            # audio files (tags, cover, waveform + spectrogram), playlists / cue sheets, tracker modules: engine/formats/audio
            from engine.tools.media.audio import inspect_audio
            return await inspect_audio(path, context)
        fmt = archive_format(path)
        # Containers always through the safe extractor; single compressed files the helper cannot read too
        if fmt is not None and (fmt.family != "single" or fmt.codec not in HELPER_CODECS):
            return await self._inspect_archive(path, arguments, context)
        return await self._inspect_path(path, arguments, context)

    async def _inspect_path(self, path: Path, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.tools.code.python_session import python_prefix
        from engine.sandbox.core import PURPOSE_SCRIPT, plan_for, run_sandboxed

        services: SettingsView = context.services
        settings = services.settings.agent
        helper = HELPERS_DIR / "file_inspector.py"
        # The file is untrusted (parsers of many formats run on it): the task sandbox, network off, only the file,
        # the helper and the interpreter's environment readable, the working folder writable
        plan = plan_for(context, purpose=PURPOSE_SCRIPT, readable=[path, helper, python_prefix(Path(settings.python_executable))],
                        cwd=context.workspace, network=False, include_project=False, timeout_s=settings.command_timeout_s)
        run = await run_sandboxed(plan, [str(settings.python_executable), str(helper), str(path),
                                         str(_preview_lines(arguments, 30))],
                                  context.workspace, settings.command_timeout_s, workspace=context.workspace,
                                  label=f"inspect_file {path.name}")
        return ToolResult(truncate(run.output.strip(), settings.max_tool_output_chars), ok=(run.code == 0))

    async def _inspect_archive(self, path: Path, arguments: dict, context: ToolContext) -> ToolResult:
        """Listing + safe extraction into a temporary folder + inspection of the first files inside."""
        from engine.formats.cad import is_cad_file
        from engine.formats.mesh3d.readers import is_3d_file
        from engine.formats.notation import is_score_file
        from engine.tools.formats.cad import inspect_cad, inspect_gerber_set
        from engine.tools.media.midi import inspect_midi, is_midi_file
        from engine.formats.photos import PHOTO_SUFFIXES
        from engine.tools.media.model3d import inspect_3d
        from engine.tools.media.notation import inspect_score

        services: SettingsView = context.services
        try:
            members, report, destination = await open_archive(path, context.workspace,
                                                              float(services.settings.agent.command_timeout_s))
        except ArchiveError as exc:
            return ToolResult.failure(f"archive not opened: {exc}")
        try:
            parts = [archive_listing_text(path, members)]
            files: list[Path] = []
            if report.backend:
                parts.append(f"(opened with {report.backend})")
            if report.skipped:
                parts.append("Not extracted (safety): " + "; ".join(report.skipped[:10]))
            inner_args = {"max_lines": min(_preview_lines(arguments, 15), 15)}
            for inner in _geo_first(report):
                if is_3d_file(inner):
                    result = await inspect_3d(inner, context, preview=False)
                elif is_midi_file(inner):
                    result = await inspect_midi(inner, context, preview=False)
                elif _is_geo(inner):
                    from engine.tools.formats.geodata import inspect_geo
                    result = await inspect_geo(inner, context, preview=False)
                elif is_score_file(inner):
                    result = await inspect_score(inner, context, preview=False)
                elif inner.suffix.lower() in PHOTO_SUFFIXES:
                    from engine.tools.media.photos import inspect_photo
                    result = await inspect_photo(inner, context, preview=False)
                elif is_cad_file(inner):
                    result = await inspect_cad(inner, context, preview=False)
                elif _is_science(inner):
                    from engine.tools.formats.scientific_files import inspect_science
                    result = await inspect_science(inner, context, preview=False)
                elif _is_graphic(inner):
                    from engine.tools.media.graphics import inspect_graphic
                    result = await inspect_graphic(inner, context, preview=False)
                else:
                    result = await self._inspect_path(inner, inner_args, context)
                parts.append(f"--- {inner.relative_to(destination)} ---\n{truncate(result.output, 2500)}")
            board = await inspect_gerber_set(sorted(report.files), context, archive_stem(path))
            if board is not None:                    # a zip of Gerbers: one combined board preview
                parts.append(board.output)
                files += board.files
            parts.append("(Files inspected in a temporary copy, already deleted: use extract_archive to keep them.)")
            return ToolResult(truncate("\n\n".join(parts), services.settings.agent.max_tool_output_chars),
                              files=files)
        finally:
            shutil.rmtree(destination, ignore_errors=True)


class ExtractArchiveTool(Tool):
    name = "extract_archive"
    path_scope = "file_write"
    path_arguments = ("destination", "path")       # the source archive too: a deny rule on its folder applies
    group = "files"
    description = (
        "Extracts an archive (zip, rar, 7z, tar.*, gz, xz, zst, iso, deb, rpm...) inside the chat's working folder, "
        "never over the user's files, and lists the files. Archive bombs and paths escaping it are refused."
    )
    input_schema = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "Archive"},
            "destination": {"type": "string", "description": "Folder in the working folder"},
        },
        "required": ["path"],
    }
    # Additive: a folder holding the user's files gets a fresh sibling instead of being overwritten
    annotations = ToolAnnotations(destructive_hint=False, idempotent_hint=False, open_world_hint=False)

    @staticmethod
    def _paths(arguments: dict, context: ToolContext) -> tuple[Path, Path]:
        """
        (archive, destination): a relative archive path starts from the open project (as in read_file), a relative
        destination from the chat's working folder (the only place it may go); no destination = extracted/<name>.
        """
        archive = resolve_target(str(arguments.get("path") or ""), context.code_root)
        workspace = Path(os.path.realpath(context.workspace))
        raw = str(arguments.get("destination") or "").strip()
        destination = resolve_target(raw, workspace) if raw else workspace / "extracted" / archive_stem(archive)
        if destination == workspace:                # the working folder itself: its own subfolder, never a sibling
            destination = workspace / "extracted" / archive_stem(archive)
        return archive, destination

    def target_paths(self, arguments: dict, context: ToolContext) -> list[Path]:
        archive, destination = self._paths(arguments, context)
        return [destination, archive]

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        if not str(arguments.get("path") or "").strip():
            return ToolResult.failure("missing path of the archive")
        archive, destination = self._paths(arguments, context)
        if not archive.is_file():
            return ToolResult.failure(f"archive not found: {archive}")
        workspace = Path(os.path.realpath(context.workspace))
        if not destination.is_relative_to(workspace):
            # Extracting elsewhere could overwrite the user's files: that needs run_shell (which asks for permission)
            return ToolResult.failure("archives can only be extracted into the chat's working folder; for other folders "
                                      "extract here and then move the files with run_shell")
        from engine.security.guards.user_files import carlegid_owned, guard_enabled
        if (guard_enabled(context.services) and destination.is_dir() and any(destination.iterdir())
                and not carlegid_owned(destination, services=context.services, workspace=context.workspace,
                                       conversation_id=context.conversation_id)):
            # Deletion guard: extracting never overwrites files already there (earlier deliverables are the user's):
            # a folder with content gets a fresh sibling instead
            number = 2
            while Path(f"{destination} ({number})").exists():
                number += 1
            destination = Path(f"{destination} ({number})")
        destination.mkdir(parents=True, exist_ok=True)
        await context.status(msg("Extracting {name}", name=archive.name))
        services: SettingsView = context.services
        timeout = float(services.settings.agent.command_timeout_s)
        try:
            # Never the raw programs straight into the destination: limits on size, count and ratio, no links
            report = await asyncio.to_thread(safe_extract, archive, destination, DEFAULT_LIMITS, timeout)
        except ArchiveError as exc:
            return ToolResult.failure(f"archive not extracted: {exc}")
        except OSError as exc:
            return ToolResult.failure(f"archive not extracted: {type(exc).__name__}: {exc}")
        files = sorted(report.files)
        listing = "\n".join(f"- {p}" for p in files[:100])
        more = f"\n... and {len(files) - 100} more files" if len(files) > 100 else ""
        skipped = ("\nNot extracted (safety): " + "; ".join(report.skipped[:10])) if report.skipped else ""
        return ToolResult(f"Extracted {len(files)} files into {destination}:\n{listing}{more}{skipped}")


def _preview_lines(arguments: dict, default: int) -> int:
    """The max_lines argument as a positive integer (a value the model typed as text or got wrong: the default)."""
    try:
        return max(int(arguments.get("max_lines") or default), 1)
    except (TypeError, ValueError):
        return default


SHAPEFILE_COMPANIONS = {".shx", ".dbf", ".prj", ".cpg", ".sbn", ".sbx", ".qix", ".fix"}


def _geo_first(report: ExtractionReport) -> list[Path]:
    """
    inner_files() with geographic files first and the companions of a shapefile (.shx / .dbf / .prj...) left out:
    they are read with their .shp. Archives without geographic files: the same list as inner_files().
    """
    files = inner_files(report, limit=len(report.files))
    shapes = {f.with_suffix("") for f in files if f.suffix.lower() == ".shp"}
    files = [f for f in files if not (f.suffix.lower() in SHAPEFILE_COMPANIONS and f.with_suffix("") in shapes)]
    return sorted(files, key=lambda f: not _is_geo(f))[:5]


def _is_geo(path: Path) -> bool:
    """A geographic file inside an archive (a zipped shapefile keeps its .dbf / .prj next to the .shp)."""
    from engine.tools.formats.geodata import is_geo_input

    return is_geo_input(path)


def _is_science(path: Path) -> bool:
    from engine.formats.scientific_files import is_science_file

    return is_science_file(path)


def _is_graphic(path: Path) -> bool:
    from engine.formats.graphics import is_graphic_file

    return is_graphic_file(path)
