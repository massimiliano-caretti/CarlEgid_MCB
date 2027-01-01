"""Describers of uploaded technical files: geodata, Fritzing sketches, SQLite, CAD, diagrams and scientific files."""

import asyncio
from pathlib import Path

from engine.core.service_views import ConversationStorage

from engine.api.routes.files.describers.common import MAX_DESCRIBED_3D_BYTES, logger


async def describe_geo_upload(services: ConversationStorage, info: dict) -> dict:
    """
    A geographic file (.geojson, .gpx, .kml, .kmz, .shp) gets a one-line description saved with it (contents, track
    length and duration, where it is), read by the model next to the attachment (geo.describe_attachments).
    Other files: unchanged.
    """
    from engine.formats.geodata.files import short_description
    from engine.tools.formats.geodata import geo_settings, is_geo_input, read_limited

    settings = geo_settings(services.settings)
    path = Path(info["path"])
    if not settings.describe_attachments or not is_geo_input(path):
        return info
    if path.stat().st_size > MAX_DESCRIBED_3D_BYTES:
        return info
    try:
        description = await asyncio.to_thread(lambda: short_description(read_limited(path, settings)))
    except Exception as exc:                      # a damaged or refused upload keeps no description
        logger.info("Geographic attachment not described: %s", exc)
        return info
    services.files.set_description(info["id"], description)
    return services.files.get(info["id"]) or info


async def describe_fritzing_upload(services: ConversationStorage, info: dict) -> dict:
    """
    A Fritzing sketch or part (.fzz, .fz, .fzp, .fzpz) gets a one-line description saved with it (parts, wires, nets
    per view, differences between the views), read by the model next to the attachment (fritzing.describe_attachments).
    Other files: unchanged.
    """
    from engine.formats.fritzing.sketch import is_fritzing_file, short_description

    settings = getattr(services.settings, "fritzing", None)
    path = Path(info["path"])
    if not getattr(settings, "describe_attachments", False) or not is_fritzing_file(path):
        return info
    if path.stat().st_size > MAX_DESCRIBED_3D_BYTES:
        return info
    try:
        description = await asyncio.to_thread(short_description, path)
    except Exception as exc:                      # a damaged or refused upload keeps no description
        logger.info("Fritzing attachment not described: %s", exc)
        return info
    services.files.set_description(info["id"], description)
    return services.files.get(info["id"]) or info


async def describe_sqlite_upload(services: ConversationStorage, info: dict) -> dict:
    """
    A SQLite database (any extension, recognised from its header) gets a one-line description saved with it (tables
    and row counts, views), read by the model next to the attachment (sqlite.describe_attachments). It is opened
    read-only with a short time limit. Other files: unchanged.
    """
    from engine.formats.sqlite import is_sqlite_file
    from engine.formats.sqlite.reader import short_description

    settings = getattr(services.settings, "sqlite", None)
    path = Path(info["path"])
    if not getattr(settings, "describe_attachments", False) or not is_sqlite_file(path):
        return info
    try:
        description = await asyncio.to_thread(short_description, path)
    except Exception as exc:                      # a damaged upload keeps no description
        logger.info("SQLite attachment not described: %s", exc)
        return info
    services.files.set_description(info["id"], description)
    return services.files.get(info["id"]) or info


async def describe_cad_upload(services: ConversationStorage, info: dict) -> dict:
    """
    A KiCad, Gerber, Excellon, DXF, DWG or Sweet Home 3D file gets a one-line description saved with it (components,
    nets, board size, layer function; rooms, area, furniture), read by the model next to the attachment
    (cad.describe_attachments). A .sh3d of any size is described: only its Home.xml is read. Other files: unchanged.
    """
    from engine.formats.cad import cad_kind
    from engine.tools.formats.cad import cad_settings, max_bytes

    settings = cad_settings(services.settings)
    path = Path(info["path"])
    if not settings.describe_attachments:
        return info
    kind = cad_kind(path)
    if kind is None or (kind != "sh3d" and path.stat().st_size > MAX_DESCRIBED_3D_BYTES):
        return info
    try:
        description = await asyncio.to_thread(cad_short_description, path, max_bytes(settings))
    except Exception as exc:                      # a damaged upload keeps no description
        logger.info("CAD attachment not described: %s", exc)
        return info
    services.files.set_description(info["id"], description)
    return services.files.get(info["id"]) or info


def cad_short_description(path: Path, limit: int) -> str:
    from engine.formats.cad import cad_kind, dxf, gerber, kicad, sh3d

    kind = cad_kind(path)
    if kind == "sh3d":
        return sh3d.short_description(path)          # its own size budget (textures and models are never read)
    module = {"kicad": kicad, "gerber": gerber, "dxf": dxf}[kind]
    return module.short_description(path, limit)


async def describe_diagram_upload(services: ConversationStorage, info: dict) -> dict:
    """
    A diagram file (draw.io, Mermaid, PlantUML, Graphviz; a .drawio.svg / .drawio.png) gets a one-line description
    saved with it (syntax, kind, nodes, edges, groups, pages), read by the model next to the attachment
    (diagrams.describe_attachments). Other files: unchanged.
    """
    from engine.formats.diagrams.formats import is_diagram_file, short_description

    settings = getattr(services.settings, "diagrams", None)
    path = Path(info["path"])
    if not getattr(settings, "describe_attachments", False) or path.stat().st_size > MAX_DESCRIBED_3D_BYTES \
            or not is_diagram_file(path):
        return info
    try:
        description = await asyncio.to_thread(short_description, path)
    except Exception as exc:                      # a damaged or refused upload keeps no description
        logger.info("Diagram attachment not described: %s", exc)
        return info
    services.files.set_description(info["id"], description)
    return services.files.get(info["id"]) or info


async def describe_science_upload(services: ConversationStorage, info: dict) -> dict:
    """
    A scientific file (FASTA / FASTQ, SAM / BAM / CRAM, VCF / BCF, BED / GFF / GTF, AnnData / loom / .mtx, PDB / mmCIF,
    FITS, infrared spectrum, whole-slide image) gets a one-line description saved with it, read by the model next to
    the attachment (science.describe_attachments). A whole-slide image marks its chat as holding health data
    (engine/formats/health/privacy.py) and its line never holds identifiers. Other files: unchanged.
    """
    from engine.formats.health.privacy import mark_health_data
    from engine.formats.scientific_files import science_family
    from engine.tools.formats.scientific_files import science_settings, short_description

    path = Path(info["path"])
    try:
        family = science_family(path)
    except OSError:
        return info
    if family is None:
        return info
    if family == "slide":
        mark_health_data(info.get("conversation_id") or "", source=f"whole-slide image {path.name}")
    if not science_settings(services.settings).describe_attachments:
        return info
    try:
        description = await asyncio.to_thread(short_description, path, services.settings)
    except Exception as exc:                      # a damaged or unsupported upload keeps no description
        logger.info("Scientific attachment not described: %s", exc)
        return info
    services.files.set_description(info["id"], description)
    return services.files.get(info["id"]) or info
