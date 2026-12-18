"""
EV-1 (agent.deliverable_checks): the requested properties of a deliverable checked against what it holds
(engine/agents/intent/properties.py, engine/agents/review/deliverable_check.py, deliverable_probes.py).

The acceptance test is the demonstration of section 4 of the evolution proposals: a disposable CSV with quantities 2
and 3 priced 10 and 5; a report whose total shows 30 FAILS against the expected 35 (recomputed from the input, never
read from the result), the corrected one passes; a second, unseen dataset (and a seeded random one) works the same, so
nothing is hard-coded; a 3D object of 12 mm fails a 120 mm request. Then: a missing part keeps the result partial, a
missing reader is unverified (never passed), a property of a kind nobody asked for is inapplicable, and the statuses
reach the delivery report and the one delivery state of the three clients. Every value is made up.
"""

from __future__ import annotations

import asyncio
import random
import struct
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.agents.intent.properties import (COMPLETE, COUNT, DURATION, FAILED, FORMAT, INAPPLICABLE, PARTIAL, PASSED,
                                             SECTION, SIZE, TOTAL, UNVERIFIED, parse_number, requested_properties)
from engine.agents.review import deliverable_check, deliverable_probes as probes
from engine.coding.verification import delivery_state

REPORT = "From {csv} write a report with the total and a separate note"


def _evaluate(request: str, outputs: list[Path], inputs: list[Path] = ()):
    props = requested_properties(request)
    found = [probes.deliverable(path) for path in outputs]
    return deliverable_check.evaluate(props, [item for item in found if item], [path.name for path in outputs],
                                      list(inputs))


def _status(props, kind: str) -> str:
    return next(item.status for item in props.items if item.kind == kind)


def _markdown_report(path: Path, rows: list[tuple[str, float, float]], total: str, note: bool = True) -> Path:
    lines = ["# Sales report", "", "| item | qty | price | amount |", "|---|---|---|---|"]
    lines += [f"| {name} | {qty:g} | {price:g} | {qty * price:g} |" for name, qty, price in rows]
    lines += [f"| **Total** | | | **{total}** |", ""]
    if note:
        lines += ["## Note", "Prices are made up for this test."]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _orders(tmp_path: Path) -> Path:
    path = tmp_path / "orders.csv"
    path.write_text("item,quantity,price\nwidget,2,10\ngadget,3,5\n", encoding="utf-8")
    return path


# --------------------------------------------------------------------------- #
# The requested properties, from the words of the request
# --------------------------------------------------------------------------- #

def test_the_properties_come_from_the_request_without_a_model():
    props = requested_properties("Using orders.csv write a report as Markdown with the total and a separate note.")
    assert [(item.id, item.kind) for item in props.items] == [("P1", TOTAL), ("P2", SECTION), ("P3", FORMAT)]
    assert props.items[1].name == "note" and props.items[2].name == "markdown"
    assert "document" in props.asked and "table" not in props.asked          # orders.csv is the input, not a result
    stated = requested_properties("Il totale deve essere 35 euro, in un file Excel")
    assert stated.items[0].expected == 35 and stated.items[1].name == "excel"
    sized = requested_properties("make a 12 x 8 x 4 cm box and a 30 second jingle, at least 10 rows")
    size = next(item for item in sized.items if item.kind == SIZE)
    assert size.values == (120.0, 80.0, 40.0) and size.unit == "mm"
    assert next(item for item in sized.items if item.kind == DURATION).expected == 30
    count = next(item for item in sized.items if item.kind == COUNT)
    assert (count.expected, count.unit, count.bound) == (10, "rows", "min")
    listed = requested_properties("Scrivi un documento con le sezioni: Premessa, Analisi, Conclusioni.")
    assert [item.name for item in listed.items] == ["introduction", "analisi", "conclusion"]


@pytest.mark.parametrize("text", ["ciao, come stai?", "what time is it?", "Explain how a heat pump works",
                                  "Grazie mille!", "summarise the attached PDF for me"])
def test_plain_chat_and_questions_ask_for_nothing(text):
    assert not requested_properties(text)


def test_numbers_are_read_as_people_write_them():
    assert [parse_number(text) for text in ("35", "35,50", "1.234,56", "1,234.56", "1 234", "0.5", "12.000")] == \
        [35, 35.5, 1234.56, 1234.56, 1234, 0.5, 12000]


# --------------------------------------------------------------------------- #
# The demonstration of section 4
# --------------------------------------------------------------------------- #

def test_a_report_showing_30_fails_against_the_35_of_the_data_and_the_corrected_one_passes(tmp_path):
    orders = _orders(tmp_path)
    rows = [("widget", 2, 10), ("gadget", 3, 5)]
    wrong = _markdown_report(tmp_path / "wrong.md", rows, "30")
    props = _evaluate(REPORT.format(csv="orders.csv"), [wrong], [orders])
    total = props.items[0]
    assert (total.kind, total.status) == (TOTAL, FAILED) and props.outcome() == PARTIAL
    assert str(total.reason) == "wrong.md: found 30, expected 35 (2 x 10 + 3 x 5, orders.csv)"
    assert _status(props, SECTION) == PASSED
    right = _markdown_report(tmp_path / "right.md", rows, "35")
    fixed = _evaluate(REPORT.format(csv="orders.csv"), [right], [orders])
    assert _status(fixed, TOTAL) == PASSED and fixed.outcome() == COMPLETE
    assert str(fixed.items[0].reason) == "right.md: found 35"
    # the second quantity becomes 4: the same report is now wrong, the recomputed 40 passes
    orders.write_text("item,quantity,price\nwidget,2,10\ngadget,4,5\n", encoding="utf-8")
    assert _status(_evaluate(REPORT.format(csv="orders.csv"), [right], [orders]), TOTAL) == FAILED
    newer = _markdown_report(tmp_path / "newer.md", [("widget", 2, 10), ("gadget", 4, 5)], "40")
    assert _status(_evaluate(REPORT.format(csv="orders.csv"), [newer], [orders]), TOTAL) == PASSED


def test_a_second_unseen_dataset_in_another_language_and_format(tmp_path):
    from docx import Document

    sales = tmp_path / "vendite.csv"
    sales.write_text("Prodotto;Qtà;Prezzo unitario\nMele;4;2,50\nPere;1;3,20\nUva;2;4,10\n", encoding="utf-8")
    request = "Dal file vendite.csv fai un report in Word con il totale e una nota finale"

    def report(name: str, total: str) -> Path:
        document = Document()
        document.add_heading("Report vendite", level=1)
        document.add_paragraph(f"Totale: {total} €")
        document.add_heading("Nota", level=2)
        document.add_paragraph("Valori inventati per il test.")
        document.save(str(tmp_path / name))
        return tmp_path / name

    wrong = _evaluate(request, [report("sbagliato.docx", "19,00")], [sales])
    assert _status(wrong, TOTAL) == FAILED and "expected 21.4 (4 x 2.5 + 1 x 3.2 + 2 x 4.1" in str(wrong.items[0].reason)
    right = _evaluate(request, [report("giusto.docx", "21,40")], [sales])
    assert [item.status for item in right.items] == [PASSED, PASSED, PASSED] and right.outcome() == COMPLETE


@pytest.mark.parametrize("seed", [7, 2026])
def test_any_dataset_is_recomputed_never_a_fixed_answer(tmp_path, seed):
    generator = random.Random(seed)
    rows = [(f"part{i}", generator.randint(1, 9), generator.randint(1, 400) / 4) for i in range(generator.randint(3, 9))]
    data = tmp_path / "parts.csv"
    data.write_text("name,qty,unit price\n" + "".join(f"{n},{q},{p}\n" for n, q, p in rows), encoding="utf-8")
    expected = sum(q * p for _, q, p in rows)
    good = _markdown_report(tmp_path / "good.md", rows, f"{expected:.2f}")
    bad = _markdown_report(tmp_path / "bad.md", rows, f"{expected + 1:.2f}")
    assert _status(_evaluate(REPORT.format(csv="parts.csv"), [good], [data]), TOTAL) == PASSED
    assert _status(_evaluate(REPORT.format(csv="parts.csv"), [bad], [data]), TOTAL) == FAILED


def _stl_box(path: Path, side_mm: float) -> Path:
    """A binary STL cube of `side_mm` (12 triangles)."""
    s = side_mm
    corners = [(x, y, z) for x in (0, s) for y in (0, s) for z in (0, s)]
    faces = [(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1), (2, 3, 7), (2, 7, 6), (0, 2, 6),
             (0, 6, 4), (1, 5, 7), (1, 7, 3)]
    data = bytearray(b"\0" * 80 + struct.pack("<I", len(faces)))
    for face in faces:
        data += struct.pack("<3f", 0, 0, 0) + b"".join(struct.pack("<3f", *corners[i]) for i in face) + b"\0\0"
    path.write_bytes(bytes(data))
    return path


def test_a_12_mm_object_fails_a_120_mm_request(tmp_path):
    request = "Crea un modello 3D di un cubo di 120 mm in STL"
    small = _evaluate(request, [_stl_box(tmp_path / "cubo.stl", 12)])
    size = next(item for item in small.items if item.kind == SIZE)
    assert size.status == FAILED and small.outcome() == PARTIAL
    assert str(size.reason) == "cubo.stl: found 12 × 12 × 12 mm, expected 120 mm"
    right = _evaluate(request, [_stl_box(tmp_path / "giusto.stl", 120)])
    assert [item.status for item in right.items] == [PASSED, PASSED]
    assert _status(_evaluate("a cube of 12 cm", [_stl_box(tmp_path / "cm.stl", 120)]), SIZE) == PASSED


# --------------------------------------------------------------------------- #
# Partial, unverified, inapplicable
# --------------------------------------------------------------------------- #

def test_a_missing_part_keeps_the_result_partial(tmp_path):
    report = _markdown_report(tmp_path / "report.md", [("widget", 2, 10), ("gadget", 3, 5)], "35", note=False)
    props = _evaluate(REPORT.format(csv="orders.csv"), [report], [_orders(tmp_path)])
    assert [item.status for item in props.items] == [PASSED, FAILED] and props.outcome() == PARTIAL
    assert str(props.items[1].reason) == "report.md: not found"
    note = tmp_path / "note.txt"                                   # a separate note, as a file of its own
    note.write_text("Prices are made up.\n", encoding="utf-8")
    assert _evaluate(REPORT.format(csv="orders.csv"), [report, note], [_orders(tmp_path)]).outcome() == COMPLETE
    nothing = _evaluate("Write a report as CSV with a summary", [tmp_path / "report.md"])
    assert _status(nothing, FORMAT) == FAILED and str(nothing.items[-1].reason) == "no file of this turn is a CSV file"


def test_a_missing_reader_or_a_value_with_nothing_to_compare_stays_unverified(tmp_path, monkeypatch):
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    for row in (["item", "qty", "price", "amount"], ["widget", 2, 10, "=B2*C2"], ["gadget", 3, 5, "=B3*C3"],
                ["Total", None, None, "=SUM(D2:D3)"]):
        sheet.append(row)
    book.save(tmp_path / "formulas.xlsx")
    props = _evaluate("From orders.csv make a spreadsheet with the total", [tmp_path / "formulas.xlsx"],
                      [_orders(tmp_path)])
    assert _status(props, TOTAL) == UNVERIFIED and props.outcome() == UNVERIFIED
    assert str(props.items[0].reason) == "formulas.xlsx: the total is a formula with no saved value"
    report = _markdown_report(tmp_path / "report.md", [("widget", 2, 10)], "20")
    alone = _evaluate("write a report with the total", [report])      # no number asked, no input table
    assert _status(alone, TOTAL) == UNVERIFIED and "nothing to compare it with" in str(alone.items[0].reason)
    video = tmp_path / "clip.mkv"
    video.write_bytes(b"\x1a\x45\xdf\xa3" + b"\0" * 64)
    monkeypatch.setattr("shutil.which", lambda name: None)             # no ffprobe on this computer
    timed = _evaluate("make a video of 20 seconds", [video])
    assert _status(timed, DURATION) == UNVERIFIED and str(timed.items[0].reason) == "no reader for .mkv files on this computer"


def test_durations_are_read_from_the_sound_itself(tmp_path):
    path = tmp_path / "jingle.wav"
    with wave.open(str(path), "wb") as sound:
        sound.setnchannels(1)
        sound.setsampwidth(2)
        sound.setframerate(8000)
        sound.writeframes(b"\0\0" * 16000)                             # 2 seconds
    assert _status(_evaluate("a 30 seconds jingle", [path]), DURATION) == FAILED
    assert _status(_evaluate("a 2 second jingle", [path]), DURATION) == PASSED
    assert _status(_evaluate("a jingle of at most 5 seconds", [path]), DURATION) == PASSED


def test_a_property_of_a_kind_nobody_asked_for_is_inapplicable(tmp_path):
    summary = tmp_path / "summary.md"
    summary.write_text("# Summary\nThe talk covers three points.\n", encoding="utf-8")
    props = _evaluate("Summarize this 30 minute video in a document", [summary])
    assert [item.status for item in props.items] == [INAPPLICABLE]


# --------------------------------------------------------------------------- #
# The turn: the answer, the delivery report, the clients' delivery state
# --------------------------------------------------------------------------- #

class _Conversations:
    def __init__(self, answer: str):
        self.messages = [{"id": "u1", "role": "user", "content": "request"},
                         {"id": "a1", "role": "assistant", "content": answer}]

    def list_messages(self, _chat):
        return [dict(m) for m in self.messages]

    def set_text(self, message_id, text):
        next(m for m in self.messages if m["id"] == message_id)["content"] = text


def _turn(tmp_path: Path, request: str, produced: list[Path], answer: str, emitted: list):
    async def emit(event):
        emitted.append(event)

    loop = SimpleNamespace(produced_files=[{"path": str(path), "name": path.name} for path in produced], tool_log=[],
                           trace=None)
    return SimpleNamespace(final_text=answer, coding_task=False, plan_turn=False, user_text=request,
                           conversation_id="chat-ev1", tool_context=SimpleNamespace(language="en", project_root=tmp_path,
                                                                                    code_root=None),
                           request=SimpleNamespace(language="en", attachment_ids=[]), loop=loop, emit=emit)


def _services(answer: str, tmp_path: Path):
    files = SimpleNamespace(get=lambda file_id: None, conversation_dir=lambda chat: tmp_path / "chat")
    return SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(deliverable_checks=True)), files=files,
                           conversations=_Conversations(answer), artifacts=None)


def test_a_partial_result_is_marked_under_the_answer_and_reaches_every_client(tmp_path, monkeypatch):
    monkeypatch.setattr("engine.storage.conversation_store.turn_snapshot.chat_messages",
                        lambda services, chat: services.conversations.messages)
    _orders(tmp_path)
    wrong = _markdown_report(tmp_path / "report.md", [("widget", 2, 10), ("gadget", 3, 5)], "30")
    answer, emitted = "Here is the report: the total is 30.", []
    services = _services(answer, tmp_path)
    turn = _turn(tmp_path, REPORT.format(csv="orders.csv"), [wrong], answer, emitted)
    text = asyncio.run(deliverable_check.after_turn(services, turn))
    assert text.startswith(answer) and "Partial result, not complete: P1 \"total\" (report.md: found 30, expected 35" in text
    assert services.conversations.messages[1]["content"] == text and len(emitted) == 1
    from engine.agents.review.delivery import property_section

    section = property_section(turn.loop)
    assert section["outcome"] == PARTIAL and [row["status"] for row in section["properties"]] == [FAILED, PASSED]
    assert section["properties"][0]["reason_key"] == "{file}: found {found}, expected {expected}"
    state = delivery_state.of_turn({"run": {"id": "run-1"}, "report": {"goal": section, "files": []}})
    assert state["outcome"] == PARTIAL and state["properties"][0]["id"] == "P1"
    # a report that says "complete" next to a failed property is still partial for every client
    forged = delivery_state.of_turn({"run": {"id": "run-2"}, "report": {"goal": {**section, "outcome": COMPLETE}}})
    assert forged["outcome"] == PARTIAL


def test_a_complete_result_leaves_the_answer_as_it_is(tmp_path, monkeypatch):
    monkeypatch.setattr("engine.storage.conversation_store.turn_snapshot.chat_messages",
                        lambda services, chat: services.conversations.messages)
    _orders(tmp_path)
    right = _markdown_report(tmp_path / "report.md", [("widget", 2, 10), ("gadget", 3, 5)], "35")
    answer, emitted = "Here is the report.", []
    turn = _turn(tmp_path, REPORT.format(csv="orders.csv"), [right], answer, emitted)
    assert asyncio.run(deliverable_check.after_turn(_services(answer, tmp_path), turn)) == answer and emitted == []
    assert turn.loop.deliverable_properties.outcome() == COMPLETE


def test_no_card_when_nothing_applies_and_no_cost_without_properties(tmp_path):
    summary = tmp_path / "summary.md"
    summary.write_text("# Summary\n", encoding="utf-8")
    answer, emitted = "Done.", []
    turn = _turn(tmp_path, "Summarize this 30 minute video in a document", [summary], answer, emitted)
    assert asyncio.run(deliverable_check.after_turn(_services(answer, tmp_path), turn)) == answer
    assert not hasattr(turn.loop, "deliverable_properties")
    plain = _turn(tmp_path, "thanks, that is all", [summary], answer, emitted)
    assert asyncio.run(deliverable_check.after_turn(_services(answer, tmp_path), plain)) == answer and emitted == []
