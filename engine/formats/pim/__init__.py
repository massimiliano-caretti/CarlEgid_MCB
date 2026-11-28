"""
Personal data files: mail archives (mbox; Outlook .pst / .ost through readpst), calendars (.ics) and contacts (.vcf).

  mbox.py    messages, threads (References / In-Reply-To, then the subject), attachments listed, search; .pst
             converted by readpst when installed
  ics.py     events / to-dos with the recurrence in words; new calendars written (icalendar)
  vcard.py   vCard 2.1 / 3.0 / 4.0 read and written (pure Python)

Used by inspect_file / summarize_document, the upload descriptions (pim.describe_attachments), the mail_archive and
calendar_contacts tools (engine/tools/formats/pim.py) and the knowledge index (one section per message / event /
contact: the loaders below are registered in engine/knowledge/document_loaders.EXTRACTORS).
"""

from __future__ import annotations

from pathlib import Path

CALENDAR_SUFFIXES = (".ics", ".ical", ".icalendar", ".ifb")
VCARD_SUFFIXES = (".vcf", ".vcard")


def is_calendar_file(path: Path) -> bool:
    return Path(path).suffix.lower() in CALENDAR_SUFFIXES


def is_vcard_file(path: Path) -> bool:
    """A .vcf / .vcard holding vCards (a .vcf can also be a genomic Variant Call Format file)."""
    from engine.formats.pim.vcard import is_vcard

    path = Path(path)
    return path.suffix.lower() in VCARD_SUFFIXES and (path.suffix.lower() == ".vcard" or is_vcard(path))


def is_personal_file(path: Path) -> bool:
    from engine.formats.pim.mbox import is_mail_archive

    return is_mail_archive(path) or is_calendar_file(path) or is_vcard_file(path)


def load_calendar_document(path: Path):
    from engine.knowledge.loaders.documents import LoadedDocument, Section
    from engine.formats.pim.ics import _sort_key, describe_item, read_calendar

    items, info = read_calendar(Path(path))
    ordered = sorted(items, key=_sort_key)
    sections = [Section(describe_item(item, with_next=False), f"{item.kind} {index}: {item.summary[:80]}")
                for index, item in enumerate(ordered, 1)]
    return LoadedDocument(sections, info.get("name") or Path(path).stem, extractor="icalendar")


def load_vcard_document(path: Path):
    from engine.knowledge.loaders.documents import LoadedDocument, Section
    from engine.formats.pim.vcard import describe_contact, read_vcards

    contacts = read_vcards(Path(path))
    sections = [Section(describe_contact(contact), f"contact {index}: {contact.name[:80]}")
                for index, contact in enumerate(contacts, 1)]
    return LoadedDocument(sections, Path(path).stem, extractor="vcard")


def load_mail_archive_document(path: Path):
    from engine.formats.pim.mbox import load_mail_archive_document as load

    return load(Path(path))


def short_description(path: Path, max_messages: int) -> str:
    """The one-line description of an uploaded mail archive, calendar or contacts file."""
    path = Path(path)
    if is_calendar_file(path):
        from engine.formats.pim.ics import short_description as describe

        return describe(path)
    if is_vcard_file(path):
        from engine.formats.pim.vcard import short_description as describe

        return describe(path)
    from engine.formats.pim.mbox import read_archive, short_description as describe

    return describe(read_archive(path, max_messages))
