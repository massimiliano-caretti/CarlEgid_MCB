"""
PEC certified e-mail (engine/formats/signatures/pec.py): transport envelopes and receipts with daticert.xml, the original
message (postacert.eml) and its attachments, the provider's S/MIME signature verified over the exact signed part
(also for messages saved with bare LF), tampering detected, the chain sent -> accepted -> delivered across files,
a folder and an mbox (read with engine/formats/pim), failures and hostile XML.
"""

from __future__ import annotations

import mailbox
from datetime import datetime, timezone

import pytest

from engine.formats.signatures.pec import (PecError, chains, describe_chains, describe_message, is_pec_file, read_pec,
                                   read_pec_bytes, read_sources)
from tests.support.samples.signature_samples import pec_message

ORIGINAL = "<orig-1@pec.test>"
COURT = "cancelleria.tribunale@civile.ptel.giustiziacert.it"


def sending(tmp_path, delivered=True):
    files = {
        "1_accettazione.eml": pec_message("accettazione", include_original=False, own_id="<a1@pec.test>"),
        "2_busta.eml": pec_message("posta-certificata", own_id="<t1@pec.test>"),
        "3_consegna.eml": (pec_message("avvenuta-consegna", own_id="<d1@pec.test>", delivery=COURT) if delivered else
                           pec_message("errore-consegna", own_id="<e1@pec.test>", include_original=False,
                                       delivery=COURT)),
    }
    for name, data in files.items():
        (tmp_path / name).write_bytes(data)
    return [tmp_path / name for name in files]


def test_transport_envelope_certified_data_original_message_and_signature(tmp_path):
    path = sending(tmp_path)[1]
    assert is_pec_file(path)
    pec = read_pec(path)
    assert pec.kind == "posta-certificata" and pec.kind_text.startswith("certified message")
    assert pec.sender == "mario.rossi@pec.test" and pec.recipients == [COURT]
    assert pec.subject == "Ricorso per decreto ingiuntivo" and pec.original_id == ORIGINAL
    assert pec.date == datetime(2026, 10, 1, 9, 31, 5, tzinfo=timezone.utc)          # 11:31:05 +0200 certified
    assert pec.provider == "PEC Provider Test" and pec.receipt_type == "completa"
    assert pec.original.subject == "Ricorso per decreto ingiuntivo" and "Si deposita" in pec.original.body
    assert [(a.name, a.data) for a in pec.original_attachments] == [("atto.pdf.p7m", b"%PDF-1.4 atto")]
    assert not pec.other_attachments                                    # the original's parts are not listed twice
    assert pec.signature.intact is True
    assert pec.signature.signatures[0].cert.common_name == "Gestore PEC di prova"
    text = describe_message(pec)
    assert "Provider signature intact" in text and "Original attachments: atto.pdf.p7m" in text


def test_altered_message_breaks_the_provider_signature():
    pec = read_pec_bytes(pec_message("accettazione", include_original=False, tamper=True), "bad.eml")
    assert pec.signature.intact is False
    assert "Provider signature DOES NOT MATCH" in describe_message(pec)


def test_message_saved_with_bare_lf_still_verifies():
    data = pec_message("avvenuta-consegna", delivery=COURT).replace(b"\r\n", b"\n")
    pec = read_pec_bytes(data, "lf.eml")
    assert pec.kind == "avvenuta-consegna" and pec.delivered_to == COURT and pec.signature.intact is True


def test_chain_across_files_and_a_folder(tmp_path):
    paths = sending(tmp_path)
    messages, notes = read_sources(list(reversed(paths)))
    grouped = chains(messages)
    assert list(grouped) == [ORIGINAL]
    assert [p.kind for p in grouped[ORIGINAL]] == ["accettazione", "posta-certificata", "avvenuta-consegna"]
    text = describe_chains(messages, notes)
    assert "1 sending(s)" in text and "delivered to 1 of 1 recipient(s)" in text
    folder_messages, _ = read_sources([tmp_path])
    assert len(folder_messages) == 3


def test_chain_in_an_mbox_with_a_non_delivery(tmp_path):
    box = mailbox.mbox(str(tmp_path / "pec.mbox"))
    for path in sending(tmp_path, delivered=False):
        box.add(path.read_bytes())
    box.add(b"From: someone@example.org\r\nSubject: hello\r\n\r\nnot a PEC\r\n")
    box.flush()
    box.close()
    messages, notes = read_sources([tmp_path / "pec.mbox"])
    assert len(messages) == 3 and any("1 message(s) skipped" in note for note in notes)
    text = describe_chains(messages, notes)
    assert "FAILURE: NON-DELIVERY notice for " + COURT in text


def test_not_a_pec_and_hostile_daticert(tmp_path):
    plain = tmp_path / "plain.eml"
    plain.write_bytes(b"From: a@b.it\r\nTo: c@d.it\r\nSubject: hi\r\n\r\nhello\r\n")
    assert not is_pec_file(plain)
    with pytest.raises(PecError):
        read_pec(plain)
    hostile = pec_message("accettazione", include_original=False).replace(
        b'<?xml version="1.0" encoding="UTF-8"?>\r\n<postacert',
        b'<?xml version="1.0"?><!DOCTYPE p [<!ENTITY x "y">]>\n<postacert')
    pec = read_pec_bytes(hostile, "hostile.eml")
    assert pec.kind == "accettazione" and any("daticert.xml not readable" in note for note in pec.notes)


def test_daticert_appended_after_the_signed_entity_is_ignored_and_flagged():
    # review 2026-10-29: smime.p7s covers only the first part; a forged daticert.xml added as a later part of the
    # multipart/signed body must not replace the certified data
    from tests.support.samples.signature_samples import daticert

    message = pec_message("avvenuta-consegna", delivery=COURT)
    forged = daticert("avvenuta-consegna", ORIGINAL, day="15/03/2026", hour="09:00:00",
                      delivery="someone.else@pec.test", recipient="someone.else@pec.test")
    extra = (b"\r\n--SIGBOUNDARY\r\nContent-Type: application/xml; name=\"daticert.xml\"\r\n"
             b"Content-Disposition: attachment; filename=\"daticert.xml\"\r\n\r\n" + forged + b"\r\n--SIGBOUNDARY--\r\n")
    evil = message[:message.rindex(b"\r\n--SIGBOUNDARY--")] + extra
    pec = read_pec_bytes(evil, "evil.eml")
    assert pec.delivered_to == COURT and pec.recipients == [COURT]
    assert pec.date == read_pec_bytes(message, "good.eml").date
    assert any("outside the signed entity" in note and "daticert.xml" in note for note in pec.notes)
    assert not any("outside the signed entity" in note for note in read_pec_bytes(message, "good.eml").notes)
