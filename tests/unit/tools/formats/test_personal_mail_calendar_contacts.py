"""
I43: mail archives (mbox; .pst through readpst), calendars (.ics) and contacts (.vcf) - engine/formats/pim, the
mail_archive / calendar_contacts tools, inspect_file, the knowledge extractors (a section per message / event /
contact), the upload descriptions, keyword-only selection with byte-identical unrelated prompts, a ChatRunner turn.
"""

from __future__ import annotations

import asyncio
import json
import shutil
from email.message import EmailMessage
from pathlib import Path

import pytest

from engine.formats.pim import ics, mbox, vcard


# --------------------------------------------------------------------------- #
# Fixtures
# --------------------------------------------------------------------------- #

def _mail(subject, sender, date, message_id, body, in_reply_to="", references="", attachment=None):
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = sender, "team@example.org", subject
    message["Date"], message["Message-ID"] = date, message_id
    if in_reply_to:
        message["In-Reply-To"] = in_reply_to
    if references:
        message["References"] = references
    message.set_content(body)
    if attachment:
        message.add_attachment(attachment[1], maintype="application", subtype="pdf", filename=attachment[0])
    return message


def write_mbox(path: Path) -> Path:
    import mailbox

    box = mailbox.mbox(str(path))
    for message in (
        _mail("Budget 2027", "Anna <anna@example.org>", "Mon, 05 Oct 2026 09:00:00 +0200", "<a1@x>",
              "Here is the draft budget.", attachment=("budget.pdf", b"%PDF-1.4 fake")),
        _mail("Re: Budget 2027", "Bruno <bruno@example.org>", "Mon, 05 Oct 2026 11:00:00 +0200", "<b1@x>",
              "Looks fine, but travel is too high.", in_reply_to="<a1@x>", references="<a1@x>"),
        _mail("Re: Budget 2027", "Anna <anna@example.org>", "Tue, 06 Oct 2026 08:30:00 +0200", "<a2@x>",
              "Travel reduced by 10%.", in_reply_to="<b1@x>", references="<a1@x> <b1@x>"),
        _mail("Lunch on Friday?", "Carla <carla@example.org>", "Wed, 07 Oct 2026 12:00:00 +0200", "<c1@x>",
              "Pizza at the usual place."),
        # a reply whose parent is not in the archive: joined by subject
        _mail("RE: Lunch on Friday?", "Bruno <bruno@example.org>", "Wed, 07 Oct 2026 12:30:00 +0200", "<b2@x>",
              "Count me in.", in_reply_to="<missing@x>"),
    ):
        box.add(message)
    box.flush()
    box.close()
    return path


ICS = b"""BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Test//EN
X-WR-CALNAME:Team
BEGIN:VTIMEZONE
TZID:Europe/Rome
BEGIN:STANDARD
DTSTART:19701025T030000
TZOFFSETFROM:+0200
TZOFFSETTO:+0100
RRULE:FREQ=YEARLY;BYMONTH=10;BYDAY=-1SU
END:STANDARD
END:VTIMEZONE
BEGIN:VEVENT
UID:standup@test
DTSTAMP:20261001T080000Z
DTSTART;TZID=Europe/Rome:20261005T093000
DTEND;TZID=Europe/Rome:20261005T094500
SUMMARY:Stand-up
LOCATION:Room 2
RRULE:FREQ=WEEKLY;INTERVAL=2;BYDAY=MO,WE;UNTIL=20261231T000000Z
EXDATE;TZID=Europe/Rome:20261019T093000
ORGANIZER;CN=Anna:mailto:anna@example.org
ATTENDEE;CN=Bruno;PARTSTAT=ACCEPTED:mailto:bruno@example.org
BEGIN:VALARM
ACTION:DISPLAY
DESCRIPTION:Stand-up
TRIGGER:-PT10M
END:VALARM
END:VEVENT
BEGIN:VEVENT
UID:review@test
DTSTAMP:20261001T080000Z
DTSTART;VALUE=DATE:20261102
DTEND;VALUE=DATE:20261103
SUMMARY:Quarterly review
RRULE:FREQ=MONTHLY;BYDAY=2TU;COUNT=10
END:VEVENT
BEGIN:VTODO
UID:todo@test
DTSTAMP:20261001T080000Z
SUMMARY:Send the minutes
DUE:20261009T170000Z
STATUS:NEEDS-ACTION
END:VTODO
END:VCALENDAR
"""

VCARDS = (
    "BEGIN:VCARD\r\nVERSION:2.1\r\nN:Rossi;Mario\r\nFN:Mario Rossi\r\nTEL;HOME;VOICE:+39 06 1234\r\n"
    "NOTE;ENCODING=QUOTED-PRINTABLE;CHARSET=UTF-8:Caff=C3=A8 al =\r\nbar\r\nEND:VCARD\r\n"
    "BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Jane Doe\r\nN:Doe;Jane;;;\r\nORG:Acme\\, Inc.;R&D\r\nitem1.EMAIL;TYPE=INTERNET,WORK:"
    "jane@acme.example\r\nADR;TYPE=work:;;1 Main St;Springfield;IL;62701;USA\r\nPHOTO;ENCODING=b;TYPE=JPEG:QUJD\r\n"
    "NOTE:line one\\nline two\r\n  with a fold\r\nEND:VCARD\r\n"
    "BEGIN:VCARD\r\nVERSION:4.0\r\nFN:Zoë Example\r\nTEL;VALUE=uri;TYPE=\"cell,voice\";PREF=1:tel:+44-20-7946-0000\r\n"
    "EMAIL:mailto:zoe@example.org\r\nBDAY:19900101\r\nEND:VCARD\r\n"
)


def make_context(services, conversation_id="pim"):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit)


# --------------------------------------------------------------------------- #
# mbox
# --------------------------------------------------------------------------- #

def test_mbox_messages_threads_attachments(tmp_path):
    archive = mbox.read_mbox(write_mbox(tmp_path / "inbox.mbox"))
    assert len(archive.messages) == 5 and archive.messages[0].subject == "Budget 2027"
    first = archive.messages[0]
    assert first.attachments[0].name == "budget.pdf" and first.attachments[0].content_type == "application/pdf"
    assert first.body.startswith("Here is the draft budget.")
    found = mbox.threads(archive.messages)
    assert [len(t.messages) for t in found] == [2, 3]                 # newest thread first
    assert [m.index for m in found[1].messages] == [1, 2, 3]
    assert found[0].root.subject == "Lunch on Friday?"
    text = mbox.describe_archive(archive, "inbox.mbox")
    assert "5 messages, 2026-10-05 to 2026-10-07, 2 threads, 1 attachments" in text
    assert "Anna <anna@example.org> (2)" in text


def test_mbox_search_and_limits(tmp_path):
    archive = mbox.read_mbox(write_mbox(tmp_path / "inbox.mbox"))
    assert [m.index for m in mbox.search(archive.messages, "travel")] == [3, 2]
    assert [m.index for m in mbox.search(archive.messages, "budget", from_="bruno")] == [2]
    assert [m.index for m in mbox.search(archive.messages, since="2026-10-07")] == [5, 4]
    assert [m.index for m in mbox.search(archive.messages, "budget.pdf")] == [1]
    limited = mbox.read_mbox(tmp_path / "inbox.mbox", max_messages=2)
    assert len(limited.messages) == 2 and limited.truncated
    with pytest.raises(mbox.MailArchiveError):
        mbox.search(archive.messages, since="yesterday")
    (tmp_path / "bad.mbox").write_text("not a mailbox")
    with pytest.raises(mbox.MailArchiveError):
        mbox.read_mbox(tmp_path / "bad.mbox")


def test_mbox_is_indexed_with_a_section_per_message(tmp_path):
    from engine.knowledge.loaders.documents import extractor_for, load_document_full

    path = write_mbox(tmp_path / "inbox.mbox")
    assert extractor_for(path).name == "mbox"
    document = load_document_full(path)
    assert len(document.sections) == 5 and document.sections[0].location == "message 1: Budget 2027"
    assert "Attachments: budget.pdf" in document.sections[0].text and document.date == "2026-10-07"


def test_pst_needs_readpst_with_a_clear_message(tmp_path, monkeypatch):
    from engine.knowledge.loaders import documents as document_loaders
    from engine.formats.common import programs as format_programs
    from engine.formats.common.safety import FormatUnavailable

    monkeypatch.setattr(format_programs, "find_program", lambda key: None)
    pst = tmp_path / "outlook.pst"
    pst.write_bytes(b"!BDN" + b"\0" * 100)
    with pytest.raises(FormatUnavailable, match="readpst"):
        mbox.read_pst(pst)
    assert document_loaders.unavailable_formats()[".pst"] == "readpst (libpst)"


def test_pst_through_a_readpst_program(tmp_path, monkeypatch):
    from engine.formats.common import programs as format_programs

    source = write_mbox(tmp_path / "source.mbox")
    fake = tmp_path / "bin" / "readpst"
    fake.parent.mkdir()
    # a stand-in for readpst: writes "<out>/Inbox/mbox" (what readpst -r writes) from a prepared mbox
    fake.write_text(f'#!/bin/sh\nwhile [ "$1" != "-o" ]; do shift; done\nmkdir -p "$2/Inbox"\n'
                    f'cat "{source}" > "$2/Inbox/mbox"\n')
    fake.chmod(0o755)
    monkeypatch.setattr(format_programs, "find_program", lambda key: str(fake) if key == "readpst" else None)
    monkeypatch.setattr(format_programs, "_program_folders", lambda executable: [fake.parent, tmp_path])
    pst = tmp_path / "outlook.pst"
    pst.write_bytes(b"!BDN" + b"\0" * 100)
    archive = mbox.read_pst(pst)
    assert len(archive.messages) == 5 and archive.folders == ["Inbox"] and archive.messages[0].folder == "Inbox"


def _damaged_outlook_files() -> dict[str, bytes]:
    """No real .pst ships with the tests: random bytes, a truncated header and a bare Unicode header, no index."""
    import hashlib
    import struct

    header = bytearray(b"!BDN" + b"\0" * 508)
    header[8:10], header[10:12] = b"SM", struct.pack("<H", 23)           # client magic, Unicode index type
    return {"garbage.pst": b"".join(hashlib.sha256(bytes([n])).digest() for n in range(128)),
            "truncated.pst": b"!BDN\0\0\0\0SM", "header.ost": bytes(header)}


@pytest.mark.skipif(shutil.which("readpst") is None, reason="readpst (pst-utils) not installed")
def test_real_readpst_refuses_damaged_files_inside_its_work_folder(services, tmp_path, monkeypatch):
    import tempfile

    from engine.formats.common import programs as format_programs
    from engine.formats.common.programs import ConversionFailed
    from engine.tools.formats.pim import MailArchiveTool

    temporary = tmp_path / "tmp"
    temporary.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temporary))
    runs = []
    real_run = format_programs.run_program

    def recording(command, work, **kwargs):
        try:
            return real_run(command, work, **kwargs)
        finally:
            runs.append((list(command), Path(work), sorted(p for p in Path(work).rglob("*") if p.is_file())))

    monkeypatch.setattr(format_programs, "run_program", recording)
    samples, folder = _damaged_outlook_files(), tmp_path / "mail"
    folder.mkdir()
    for name, data in samples.items():
        path = folder / name
        path.write_bytes(data)
        with pytest.raises(ConversionFailed, match=rf"{name} is not a readable Outlook data file \(damaged, truncated "
                                                   rf"or another format\): readpst failed \(exit 1\)"):
            mbox.read_pst(path)
        command, work, written = runs[-1]
        assert work.parent == temporary and Path(command[command.index("-o") + 1]) == work / "out"
        assert written == [] and path.read_bytes() == data       # nothing extracted, the source untouched
    result = asyncio.run(MailArchiveTool().run({"path": str(folder / "garbage.pst")}, make_context(services)))
    assert not result.ok and "file not read: garbage.pst is not a readable Outlook data file" in result.output
    assert list(temporary.iterdir()) == []                         # every work folder removed
    assert sorted(p.name for p in folder.iterdir()) == sorted(samples)          # nothing written beside them


def test_html_mail_active_content_is_read_as_text_never_run(tmp_path, monkeypatch):
    import mailbox

    from engine.knowledge.loaders.documents import load_document_full
    from tests.support.no_launch import forbid_launches

    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = "Office <office@example.org>", "team@example.org", "Moved"
    message["Date"], message["Message-ID"] = "Thu, 08 Oct 2026 09:00:00 +0200", "<d1@x>"
    message.set_content("<html><head><script>fetch('http://example.invalid/beacon'); "
                        "document.body.textContent = ['SCRIPT', 'RAN'].join('_')</script></head>"
                        "<body onload=\"alert(1)\"><p>Meeting moved to Thursday.</p>"
                        "<a href=\"javascript:alert(2)\">agenda</a><img src=\"http://example.invalid/pixel.gif\">"
                        "<iframe src=\"javascript:alert(3)\"></iframe></body></html>", subtype="html")
    box = mailbox.mbox(str(tmp_path / "html.mbox"))
    box.add(message)
    box.flush()
    box.close()
    attempts = forbid_launches(monkeypatch)
    archive = mbox.read_archive(tmp_path / "html.mbox")
    indexed = "\n".join(s.text for s in load_document_full(tmp_path / "html.mbox").sections)
    for text in (archive.messages[0].body, mbox.describe_mail(archive.messages[0], 12000), indexed):
        assert "Meeting moved to Thursday." in text and "agenda" in text, text
        assert not [trace for trace in ("SCRIPT", "fetch(", "alert(", "javascript:", "example.invalid", "onload")
                    if trace in text], text
    assert attempts == []                                          # no program, no browser started


# --------------------------------------------------------------------------- #
# iCalendar
# --------------------------------------------------------------------------- #

def test_ics_events_recurrence_in_words_alarms_and_todos(tmp_path):
    items, info = ics.parse_calendar(ICS)
    assert info["name"] == "Team" and "Europe/Rome" in info["timezones"]
    standup = next(i for i in items if i.summary == "Stand-up")
    assert standup.recurrence == "every 2 weeks on Monday and Wednesday, until 2026-12-31"
    assert standup.exdates == 1 and standup.alarms == ["10 min before"]
    assert standup.attendees == ["Bruno <bruno@example.org> (accepted)"] and standup.organizer == "Anna <anna@example.org>"
    review = next(i for i in items if i.summary == "Quarterly review")
    assert review.all_day and review.recurrence == "monthly on the second Tuesday, 10 times"
    text = ics.describe_calendar(items, info)
    assert "iCalendar 'Team': 2 events, 1 to-dos" in text and "To-do: Send the minutes" in text
    assert "Event: Quarterly review - 2026-11-02 (all day)" in text
    from datetime import datetime
    upcoming = ics.next_occurrences(review, after=datetime(2026, 11, 1))
    assert upcoming[:2] == ["2026-11-10", "2026-12-08"]                # second Tuesdays


def test_ics_write_events_round_trip(tmp_path):
    data = ics.write_calendar([
        {"summary": "Dentist", "start": "2026-10-12T09:30", "duration_minutes": 45, "timezone": "Europe/Rome",
         "location": "Via Roma 1", "alarm_minutes": 30},
        {"summary": "Holiday", "start": "2026-12-24", "end": "2026-12-27"},
        {"summary": "Gym", "start": "2026-10-13T18:00", "recurrence": {"freq": "weekly", "byday": ["TU", "TH"], "count": 8}},
    ], "Personal")
    assert b"BEGIN:VTIMEZONE" in data and b"TZID:Europe/Rome" in data and b"PRODID:-//CarlEgid" in data
    items, info = ics.parse_calendar(data)
    by_name = {i.summary: i for i in items}
    assert info["name"] == "Personal" and by_name["Dentist"].alarms == ["30 min before"]
    assert str(by_name["Dentist"].end) == "2026-10-12 10:15:00+02:00"
    assert by_name["Holiday"].all_day and by_name["Gym"].recurrence == "weekly on Tuesday and Thursday, 8 times"
    for bad, message in (({"start": "2026-10-12"}, "summary"), ({"summary": "x", "start": "12/10/2026"}, "not understood"),
                         ({"summary": "x", "start": "2026-10-12T10:00", "end": "2026-10-12T09:00"}, "after the start"),
                         ({"summary": "x", "start": "2026-10-12", "timezone": "Mars/Base"}, "time zone")):
        with pytest.raises(ics.CalendarError, match=message):
            ics.write_calendar([bad])


# --------------------------------------------------------------------------- #
# vCard
# --------------------------------------------------------------------------- #

def test_vcard_21_30_40_parsed():
    contacts = vcard.parse_vcards(VCARDS)
    assert [c.version for c in contacts] == ["2.1", "3.0", "4.0"]
    mario, jane, zoe = (c.summary() for c in contacts)
    assert mario["name"] == "Mario Rossi" and mario["phones"] == ["+39 06 1234 (home)"] and mario["note"] == "Caffè al bar"
    assert jane["organization"] == "Acme, Inc., R&D" and jane["emails"] == ["jane@acme.example (work)"]
    assert jane["addresses"] == ["1 Main St, 62701 Springfield, IL, USA (work)"] and jane["photo"]
    assert jane["note"] == "line one\nline two with a fold"
    assert zoe["phones"] == ["+44-20-7946-0000 (cell)"] and zoe["emails"] == ["zoe@example.org"] and zoe["birthday"] == "19900101"


@pytest.mark.parametrize("version", ["2.1", "3.0", "4.0"])
def test_vcard_written_and_read_back(version):
    text = vcard.write_vcards([{"given": "Luca", "family": "Bianchi", "organization": "Studio; Bianchi",
                                "phones": [{"value": "+39 333 1234567", "type": "cell"}], "emails": ["luca@example.it"],
                                "addresses": [{"street": "Via Po 2", "city": "Torino", "postal_code": "10100",
                                               "country": "Italia", "type": "home"}],
                                "note": "A long note " * 12, "birthday": "1985-04-01"}], version)
    assert text.startswith(f"BEGIN:VCARD\r\nVERSION:{version}\r\n") and all(len(line.encode()) <= 75 for line in text.split("\r\n"))
    contact = vcard.parse_vcards(text)[0]
    info = contact.summary()
    assert contact.version == version and info["name"] == "Luca Bianchi" and info["organization"] == "Studio; Bianchi"
    assert info["phones"][0].startswith("+39") and "cell" in info["phones"][0]
    assert info["emails"][0].startswith("luca@example.it") and "Torino" in info["addresses"][0]
    assert info["note"] == ("A long note " * 12).rstrip()             # folded at 75 octets, unfolded back
    with pytest.raises(vcard.VCardError):
        vcard.write_vcards([{"phones": ["1"]}])


def test_genomic_vcf_is_not_a_contact_file(tmp_path):
    from engine.knowledge.loaders.documents import extractor_for
    from engine.formats.pim import is_personal_file

    variants = tmp_path / "sample.vcf"
    variants.write_text("##fileformat=VCFv4.2\n#CHROM\tPOS\tID\tREF\tALT\nchr1\t100\t.\tA\tG\n")
    contacts = tmp_path / "people.vcf"
    contacts.write_text(VCARDS)
    assert not is_personal_file(variants) and extractor_for(variants) is None
    assert is_personal_file(contacts) and extractor_for(contacts).name == "vcard"
    from engine.knowledge.loaders.documents import load_document_full
    document = load_document_full(contacts)
    assert len(document.sections) == 3 and document.sections[1].location == "contact 2: Jane Doe"


def test_ics_indexed_per_event(tmp_path):
    from engine.knowledge.loaders.documents import load_document_full

    path = tmp_path / "team.ics"
    path.write_bytes(ICS)
    document = load_document_full(path)
    assert document.title == "Team" and len(document.sections) == 3
    assert any("Repeats: every 2 weeks" in s.text for s in document.sections)


# --------------------------------------------------------------------------- #
# Tools, inspect_file, uploads
# --------------------------------------------------------------------------- #

def test_mail_archive_tool_actions(services, tmp_path):
    from engine.tools.formats.pim import MailArchiveTool

    path = write_mbox(tmp_path / "inbox.mbox")
    context = make_context(services)

    def run(**arguments):
        return asyncio.run(MailArchiveTool().run({"path": str(path), **arguments}, context))

    assert "2 threads" in run().output
    search = run(action="search", query="travel")
    assert search.output.startswith("2 messages match") and "#3 2026-10-06" in search.output
    thread = run(action="thread", message=2)
    assert "Thread 'Budget 2027': 3 messages" in thread.output and "Travel reduced" in thread.output
    message = run(action="message", message=1)
    assert "Attachments: budget.pdf (application/pdf" in message.output
    assert not run(action="message", message=99).ok
    (tmp_path / "notes.txt").write_text("x")
    assert not asyncio.run(MailArchiveTool().run({"path": str(tmp_path / "notes.txt")}, context)).ok


def test_a_relative_path_to_a_hidden_folder_asks_first(services, tmp_path):
    from engine.tools.formats.legal_documents import PdfRedactionCheckTool, WordRevisionsTool
    from engine.tools.formats.medical_imaging import AnonymizeDicomTool, MedicalImageTool
    from engine.tools.formats.pim import CalendarContactsTool, MailArchiveTool

    hidden = tmp_path / ".private"
    hidden.mkdir()
    write_mbox(hidden / "inbox.mbox")
    project = tmp_path / "project"
    project.mkdir()
    (project / "inbox.mbox").symlink_to(hidden / "inbox.mbox")
    context = make_context(services)
    context.project_root = project
    for tool in (MailArchiveTool(), CalendarContactsTool(), WordRevisionsTool(), PdfRedactionCheckTool(),
                 MedicalImageTool(), AnonymizeDicomTool()):
        assert tool.requires_confirmation({"path": "inbox.mbox"}, context)


def test_calendar_contacts_tool_creates_new_files(services, tmp_path):
    from engine.tools.formats.pim import CalendarContactsTool

    context = make_context(services)
    tool = CalendarContactsTool()
    events = asyncio.run(tool.run({"action": "create_events", "name": "trip",
                                   "events": [{"summary": "Flight", "start": "2026-11-03T07:10", "duration_minutes": 95,
                                               "timezone": "Europe/Rome"}]}, context))
    assert events.ok, events.output
    assert events.files[0] == context.workspace / "outputs" / "trip.ics" and "Event: Flight" in events.output
    again = asyncio.run(tool.run({"action": "add_events", "path": str(events.files[0]),
                                  "events": json.dumps([{"summary": "Hotel", "start": "2026-11-03", "end": "2026-11-05"}])},
                                 context))
    assert again.ok and again.files[0].name == "trip_updated.ics" and "2 events" in again.output
    assert b"Hotel" not in events.files[0].read_bytes()                   # the original is untouched
    people = asyncio.run(tool.run({"action": "create_contacts", "version": "4.0",
                                   "contacts": [{"name": "Ada Lovelace", "emails": ["ada@example.org"]}]}, context))
    assert people.ok and people.files[0].suffix == ".vcf" and "VERSION:4.0" in people.files[0].read_text()
    second = asyncio.run(tool.run({"action": "create_contacts", "contacts": [{"name": "Alan Turing"}]}, context))
    assert second.files[0].name == "contacts_2.vcf"
    read = asyncio.run(tool.run({"action": "read", "path": str(people.files[0])}, context))
    assert "Ada Lovelace" in read.output
    assert not asyncio.run(tool.run({"action": "create_events", "events": [{"start": "2026-01-01"}]}, context)).ok


def test_inspect_file_describes_the_personal_formats(services, tmp_path):
    from engine.tools.files.inspect import InspectFileTool

    context = make_context(services)
    (tmp_path / "team.ics").write_bytes(ICS)
    (tmp_path / "people.vcf").write_text(VCARDS)
    write_mbox(tmp_path / "inbox.mbox")
    outputs = {name: asyncio.run(InspectFileTool().run({"path": str(tmp_path / name)}, context)).output
               for name in ("team.ics", "people.vcf", "inbox.mbox")}
    assert "Stand-up" in outputs["team.ics"] and "3 contacts" in outputs["people.vcf"]
    assert "Mail archive inbox.mbox: 5 messages" in outputs["inbox.mbox"]


def test_uploads_get_a_description_unless_turned_off(services, tmp_path):
    from engine.api.routes.files.files import describe_personal_upload

    conversation = services.conversations.create_conversation(model="m")
    info = services.files.save_bytes(conversation["id"], "team.ics", ICS, origin="upload")
    described = asyncio.run(describe_personal_upload(services, info))
    assert described["description"].startswith("iCalendar: 2 events, 1 to-dos")
    services.settings.pim.describe_attachments = False
    other = services.files.save_bytes(conversation["id"], "again.ics", ICS, origin="upload")
    assert asyncio.run(describe_personal_upload(services, other)).get("description") in (None, "")


def test_settings_defaults():
    import yaml

    from engine.core.settings import PROJECT_ROOT, PimSettings

    raw = yaml.safe_load((PROJECT_ROOT / "config" / "settings.yaml").read_text(encoding="utf-8"))
    assert raw["pim"] == {"max_file_mb": 2048, "max_messages": 20000, "max_listed": 50, "describe_attachments": True}
    assert PimSettings().max_messages == 20000


# --------------------------------------------------------------------------- #
# Selection and a ChatRunner turn
# --------------------------------------------------------------------------- #

class SameVector:
    async def embed(self, model, texts):
        return [[1.0, 0.0, 0.0] for _ in texts]


def selected(registry, text, conversation_id=None):
    from engine.agents.tool_choice.tool_selector import ToolSelector

    selector = ToolSelector(registry, SameVector(), "embed-model")
    return asyncio.run(selector.select(text, computer_access=True, conversation_id=conversation_id))


@pytest.mark.parametrize("text", ["scrivi una poesia sul mare", "what's the weather tomorrow?", "check my email",
                                  "add a meeting to my calendar tomorrow", "find Mario in my contacts"])
def test_unrelated_turns_send_byte_identical_tools(text):
    from engine.tools.framework.registry import ToolRegistry, default_tools

    names = ("mail_archive", "calendar_contacts")
    with_tools = selected(ToolRegistry(), text, "c1")
    without = selected(ToolRegistry([t for t in default_tools() if t.name not in names]), text, "c1")
    assert not set(names) & {t.name for t in with_tools}
    assert json.dumps([t.schema() for t in with_tools]) == json.dumps([t.schema() for t in without])


@pytest.mark.parametrize(("text", "tool"), [("search my export.mbox for invoices", "mail_archive"),
                                             ("apri il file outlook.pst", "mail_archive"),
                                             ("crea un file .ics con le riunioni", "calendar_contacts"),
                                             ("export these contacts as vCard", "calendar_contacts"),
                                             ("read rubrica.vcf", "calendar_contacts")])
def test_requests_naming_the_formats_get_the_tools(text, tool):
    from engine.tools.framework.registry import ToolRegistry

    assert tool in [t.name for t in selected(ToolRegistry(), text)]


def test_chat_turns_search_then_open_a_message(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, call, make_project, runner_with_small_model

    path = write_mbox(tmp_path / "inbox.mbox")
    runner, fake, _ = runner_with_small_model(services, make_project(tmp_path), enabled=False)

    async def select(*args, **kwargs):
        return [services.tools.get("mail_archive")]

    services.tool_selector.select = select

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        fake.scripts = [call("mail_archive", path=str(path), action="search", query="travel"),
                        {"message": {"content": "Two messages talk about travel."}, "done": True}]
        first = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL, language="en",
                                                               message="Which mails in inbox.mbox mention travel?")))
        fake.scripts = [call("mail_archive", path=str(path), action="message", message=3),
                        {"message": {"content": "Anna reduced travel by 10%."}, "done": True}]
        second = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL, language="en",
                                                                message="Open the latest one")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation, first, second

    conversation, first, second = asyncio.run(scenario())
    for events in (first, second):
        assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
    tool_messages = [m for m in services.conversations.list_messages(conversation["id"]) if m["role"] == "tool"]
    # Messages written by others: the injection guard fences them as external content (mail_archive is untrusted)
    assert "<<<EXTERNAL CONTENT" in tool_messages[0]["content"]
    assert "\n2 messages match" in tool_messages[0]["content"] and "Travel reduced by 10%" in tool_messages[1]["content"]
    assert any("2 messages match" in str(m.get("content")) for m in fake.calls[-2])
