"""Describers of uploaded personal and official documents: personal data, health, fiscal, finance, legislation,
medical imaging, signed and legal documents.
"""

import asyncio
from pathlib import Path

from engine.core.service_views import ConversationStorage

from engine.api.routes.files.describers.common import MAX_DESCRIBED_3D_BYTES, logger


async def describe_personal_upload(services: ConversationStorage, info: dict) -> dict:
    """
    A mail archive (.mbox, .pst with readpst), calendar (.ics) or contacts file (.vcf vCard) gets a one-line
    description saved with it (messages / threads, events, contacts), read by the model next to the attachment
    (pim.describe_attachments). Other files: unchanged.
    """
    from engine.formats.pim import is_personal_file, short_description
    from engine.tools.formats.pim import pim_settings

    settings = pim_settings(services.settings)
    path = Path(info["path"])
    if not settings.describe_attachments or not is_personal_file(path):
        return info
    if path.stat().st_size > MAX_DESCRIBED_3D_BYTES:     # a large archive would hold the upload answer: inspect_file reads it
        return info
    try:
        description = await asyncio.to_thread(short_description, path, int(settings.max_messages))
    except Exception as exc:                      # a damaged upload, or readpst missing: no description
        logger.info("Personal-data attachment not described: %s", exc)
        return info
    services.files.set_description(info["id"], description)
    return services.files.get(info["id"]) or info


async def describe_health_upload(services: ConversationStorage, info: dict) -> dict:
    """
    A health file (EDF / BDF, WFDB, HL7 aECG, HL7 v2, FHIR) gets a one-line description saved with it, WITHOUT the patient's
    identifiers (health.describe_attachments), and its chat is marked as holding health data (engine/formats/health/privacy:
    an expert call then always asks first). Other files: unchanged.
    """
    from engine.formats.health import is_health_file, mark_health_data
    from engine.tools.formats.health import health_settings, short_description

    path = Path(info["path"])
    try:
        if not is_health_file(path):
            return info
    except OSError:
        return info
    mark_health_data(info.get("conversation_id") or "")
    settings = health_settings(services.settings)
    if not settings.describe_attachments or path.stat().st_size > MAX_DESCRIBED_3D_BYTES:
        return info
    try:
        description = await asyncio.to_thread(short_description, path)
    except Exception as exc:                      # a damaged upload keeps no description
        logger.info("Health attachment not described: %s", exc)
        return info
    services.files.set_description(info["id"], description)
    return services.files.get(info["id"]) or info


async def describe_fiscal_upload(services: ConversationStorage, info: dict) -> dict:
    """
    An Italian tax file (FatturaPA .xml / .xml.p7m / zip of invoices, SdI receipt, LIPE, receipts XML, AdE fixed-width
    supply) gets a one-line description saved with it (type, number, date, parties, total, check errors), read by
    the model next to the attachment (fiscal.describe_attachments). Other files: unchanged.
    """
    from engine.formats.fiscal import is_fiscal_file, short_description

    settings = getattr(services.settings, "fiscal", None)
    path = Path(info["path"])
    if not getattr(settings, "describe_attachments", False) or path.stat().st_size > MAX_DESCRIBED_3D_BYTES:
        return info
    try:
        if not await asyncio.to_thread(is_fiscal_file, path):
            return info
        description = await asyncio.to_thread(short_description, path,
                                              bool(getattr(settings, "mask_personal_ids", True)))
    except Exception as exc:                      # a damaged or refused upload keeps no description
        logger.info("Tax file attachment not described: %s", exc)
        return info
    services.files.set_description(info["id"], description)
    return services.files.get(info["id"]) or info


async def describe_finance_upload(services: ConversationStorage, info: dict) -> dict:
    """
    An accounting or bank file (XBRL / iXBRL statement, CBI, camt, pain, MT940, OFX, QIF, SAF-T) gets a one-line
    description saved with it (company, periods, totals; movements and whether the balances match; checks), read by
    the model next to the attachment (finance.describe_attachments). Other files: unchanged.
    """
    from engine.formats.finance import is_finance_file
    from engine.tools.formats.finance import describe_upload, finance_settings

    settings = finance_settings(services.settings)
    path = Path(info["path"])
    if not settings.describe_attachments or path.stat().st_size > MAX_DESCRIBED_3D_BYTES or not is_finance_file(path):
        return info
    try:
        description = await asyncio.to_thread(describe_upload, path, settings)
    except Exception as exc:                      # a damaged or refused upload keeps no description
        logger.info("Financial attachment not described: %s", exc)
        return info
    services.files.set_description(info["id"], description)
    return services.files.get(info["id"]) or info


async def describe_legislation_upload(services: ConversationStorage, info: dict) -> dict:
    """
    A law in Akoma Ntoso / Normattiva (NIR) XML gets a one-line description saved with it (type, title, date, version,
    articles, references), read by the model next to the attachment (legislation.describe_attachments).
    """
    from engine.formats.legislation import is_legislation_file, read_legislation, short_description

    settings = getattr(services.settings, "legislation", None)
    path = Path(info["path"])
    if not getattr(settings, "describe_attachments", False) or not is_legislation_file(path):
        return info
    try:
        description = await asyncio.to_thread(lambda: short_description(read_legislation(path)))
    except Exception as exc:                      # a damaged or refused upload keeps no description
        logger.info("Legislation attachment not described: %s", exc)
        return info
    services.files.set_description(info["id"], description)
    return services.files.get(info["id"]) or info


async def describe_medical_upload(services: ConversationStorage, info: dict) -> dict:
    """
    A medical image (DICOM file / DICOMDIR, NIfTI, NRRD, MetaImage, Analyze) gets a one-line description saved with it
    (modality, size, series; NEVER the patient's identifiers: "identifiers present (hidden)"), read by the model next
    to the attachment (medimaging.describe_attachments). The chat is marked as holding health data
    (engine/formats/medical_imaging/health.py: its expert calls ask with a health-data warning, or are refused). With a model server
    that is not on this computer / the local network, no description is written. Other files: unchanged.
    """
    from engine.formats.medical_imaging import is_medical_file
    from engine.formats.medical_imaging.health import mark_chat, medimaging_settings, remote_chat_model

    settings = medimaging_settings(services.settings)
    path = Path(info["path"])
    if not is_medical_file(path):
        return info
    mark_chat(services.settings, info.get("conversation_id"))
    if not settings.describe_attachments or path.stat().st_size > int(settings.max_file_mb) * 1024 * 1024 \
            or remote_chat_model(services.settings, ""):
        return info

    def describe() -> str:
        from engine.formats.medical_imaging.detect import is_dicom_file
        from engine.formats.medical_imaging.volume import voxel_budget

        limit = int(settings.max_file_mb) * 1024 * 1024
        if is_dicom_file(path):
            from engine.formats.medical_imaging.dicom import short_description

            return short_description(path, limit)
        from engine.formats.medical_imaging.volumes import short_description

        return short_description(path, voxel_budget(settings), limit)

    try:
        description = await asyncio.to_thread(describe)
    except Exception as exc:                      # a damaged upload (or one whose .img has no .hdr): no description
        logger.info("Medical image attachment not described: %s", exc)
        return info
    services.files.set_description(info["id"], description)
    return services.files.get(info["id"]) or info


async def describe_signed_upload(services: ConversationStorage, info: dict) -> dict:
    """
    A signed or time-stamped file (.p7m, .p7s, .tsd, .m7m, .tsr) or a PEC message (.eml with daticert.xml) gets a
    one-line description saved with it (content, signers, integrity; kind of PEC receipt), read by the model next to
    the attachment (signatures.describe_attachments). Other files: unchanged.
    """
    from engine.formats.signatures import is_signature_file
    from engine.formats.signatures.pec import is_pec_file
    from engine.tools.formats.signatures import signatures_settings, upload_description

    settings = signatures_settings(services.settings)
    path = Path(info["path"])
    if not settings.describe_attachments or not (is_signature_file(path) or is_pec_file(path)):
        return info
    if path.stat().st_size > MAX_DESCRIBED_3D_BYTES:
        return info
    try:
        description = await asyncio.to_thread(upload_description, path, services.settings)
    except Exception as exc:                      # a damaged upload: no description
        logger.info("Signed attachment not described: %s", exc)
        return info
    services.files.set_description(info["id"], description)
    return services.files.get(info["id"]) or info


async def describe_legal_upload(services: ConversationStorage, info: dict) -> dict:
    """
    An uploaded .docx with tracked changes / comments or a PDF with covered text, hidden content, metadata, history,
    attachments or JavaScript gets a one-line review note added to its description (legaldocs.describe_attachments,
    off by default). Other files: unchanged.
    """
    from engine.formats.legal_documents import is_docx, is_pdf, short_description

    settings = getattr(services.settings, "legaldocs", None)
    path = Path(info["path"])
    if not getattr(settings, "describe_attachments", False) or not (is_docx(path) or is_pdf(path)) \
            or path.stat().st_size > MAX_DESCRIBED_3D_BYTES:
        return info
    try:
        note = await asyncio.to_thread(short_description, path, settings.max_pdf_pages)
    except Exception as exc:                      # a damaged or refused upload keeps its description
        logger.info("Legal document attachment not described: %s", exc)
        return info
    if not note:
        return info
    existing = (info.get("description") or "").strip()
    services.files.set_description(info["id"], f"{existing} {note}".strip())
    return services.files.get(info["id"]) or info
