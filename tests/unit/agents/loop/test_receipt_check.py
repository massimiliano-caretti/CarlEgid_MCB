"""
The receipts checked by the loop (engine/agents/loop/receipt_check.py, SG-2) and the final answer that cannot tell a
failed receipt as done (failure_report.py):

  - all pass: the result is byte-identical (zero tokens); one fails: a failure with "Y (claimed: X)", its failed
    files and success cards gone; not verified in time: one honest line, the call stays a success;
  - zero cost: a call of ANY registered tool without receipts never reaches a probe (seeded over the whole registry),
    and the tools declaring file receipts are exactly the media makers;
  - the cost of a local receipt is measured (well under 50 ms);
  - "Fatto, ho inviato l'email" after the email's receipt failed is not a told failure, even with a failure word
    elsewhere; a failed receipt stays open when other calls ran after it.
"""

from __future__ import annotations

import asyncio
import random
import statistics
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.agents.loop import failure_report, receipt_check
from engine.tools.framework import receipt_probes
from engine.tools.framework import receipts as r
from engine.tools.framework.base import ToolResult

MEDIA_TOOLS = {"generate_image", "generate_video", "text_to_audio", "generate_music", "extend_video",
               "add_audio_to_video", "speak_with_voice", "create_3d_model", "create_3d_scene"}


def _loop(tools=None, enabled=True):
    events = []
    trace = SimpleNamespace(event=lambda name, text, problem=False: events.append((name, text, problem)))
    loop = SimpleNamespace(
        _config=SimpleNamespace(coding=False, stream_to_user=True), _trace=trace, _tools=tools or {},
        _hidden_tools={}, _ctx=SimpleNamespace(services=SimpleNamespace(), language="it"),
        _services=SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(verified_results=enabled))),
        tool_log=[], tool_outputs=[])
    loop.events = events
    return loop


def _call(name="send_email"):
    return {"id": "c1", "name": name, "arguments": {}}


def run(coro):
    return asyncio.run(coro)


def test_all_receipts_pass_and_the_result_is_unchanged(tmp_path):
    made = tmp_path / "out.txt"
    made.write_text("data")
    result = ToolResult("File written.", files=[made], receipts=[r.file_written(made)])
    before = (result.output, result.ok, list(result.files))
    loop = _loop()
    run(receipt_check.after_call(loop, _call("write_file"), result))
    assert (result.output, result.ok, list(result.files)) == before
    assert loop.events[0][0] == "receipt" and loop.events[0][2] is False


def test_a_failed_receipt_turns_the_result_into_a_failure_with_the_evidence(tmp_path):
    result = ToolResult("Email sent to a@x.org, b@x.org", cards=[{"kind": "x"}],
                        receipts=[r.message_sent("email", ["a@x.org", "b@x.org"], refused={"b@x.org": "550 unknown"})])
    loop = _loop()
    run(receipt_check.after_call(loop, _call(), result))
    assert not result.ok and result.error_kind == "execution" and result.cards is None
    assert result.output.startswith("ERROR: the effect is not there: the email server refused 1 recipient(s) "
                                    "(b@x.org: 550 unknown) (claimed: sent the email message to a@x.org, b@x.org)")
    assert "The tool's report was: Email sent to a@x.org, b@x.org" in result.output
    assert receipt_check.failed_tools(loop) == {"send_email"} and loop.events[0][2] is True


def test_the_failed_files_leave_the_result_and_the_good_ones_stay(tmp_path):
    good, bad = tmp_path / "a.png", tmp_path / "b.png"
    good.write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(20))
    bad.write_text("<html>502 Bad Gateway</html>")
    tool = SimpleNamespace(file_receipts=r.MEDIA)
    result = ToolResult("Images created", files=[good, bad])
    run(receipt_check.after_call(_loop({"generate_image": tool}), _call("generate_image"), result))
    assert not result.ok and result.files == [good] and "b.png: its bytes are not a PNG file" in result.output


def test_a_receipt_not_verified_in_time_is_said_and_stays_a_success(monkeypatch):
    async def slow(receipt, context):
        await asyncio.sleep(5)
        return r.PASS, ""

    monkeypatch.setitem(receipt_probes.PROBES, "slow", (slow, "async"))
    monkeypatch.setattr(receipt_probes, "DEFAULT_TIMEOUT_S", 0.05)
    original = receipt_probes.verify

    async def quick(receipts, context, timeout=0.05):
        return await original(receipts, context, timeout)

    monkeypatch.setattr(receipt_probes, "verify", quick)
    result = ToolResult("Done.", receipts=[r.Receipt("slow", "thing", claim="restarted the thing")])
    run(receipt_check.after_call(_loop(), _call("run_shell"), result))
    assert result.ok and result.output == ("Done.\n[Not verified] restarted the thing (no answer within 0.05 s): say it "
                                           "could not be confirmed, never that it is certain.")


def test_switched_off_or_failed_calls_are_not_probed(monkeypatch):
    async def never(*args, **kwargs):
        raise AssertionError("probed")

    monkeypatch.setattr(receipt_probes, "verify", never)
    receipt = r.message_sent("email", ["a@x.org"], refused={"a@x.org": "550"})
    run(receipt_check.after_call(_loop(enabled=False), _call(), ToolResult("sent", receipts=[receipt])))
    run(receipt_check.after_call(_loop(), _call(), ToolResult("ERROR: x", ok=False, receipts=[receipt])))


# --------------------------------------------------------------------------- #
# Zero cost: every registered tool without a receipt
# --------------------------------------------------------------------------- #

def test_no_registered_tool_without_receipts_reaches_a_probe(monkeypatch, tmp_path):
    from tests.support.registered_tools import unique_tools

    async def never(*args, **kwargs):
        raise AssertionError("probed")

    monkeypatch.setattr(receipt_probes, "verify", never)
    tools = unique_tools()
    declared = {name for name, tool in tools.items() if getattr(tool, "file_receipts", "")}
    assert declared == MEDIA_TOOLS
    seeded = random.Random(20261218)
    loop = _loop(tools)
    for name, tool in tools.items():
        if name in declared:
            continue
        files = [tmp_path / f"f{index}.{seeded.choice(['png', 'mp4', 'txt'])}" for index in range(seeded.randint(0, 3))]
        output = "".join(seeded.choice("abcdef \n") for _ in range(seeded.randint(0, 80)))
        result = ToolResult(output, files=list(files))
        run(receipt_check.after_call(loop, _call(name), result))
        assert (result.output, result.ok, result.files) == (output, True, files), name
    assert loop.events == []


def test_the_cost_of_a_call_without_receipts_and_of_a_local_receipt(tmp_path):
    loop = _loop({"write_file": SimpleNamespace()})
    plain = ToolResult("ok")

    async def measure(result, rounds):
        times = []
        for _ in range(rounds):
            started = time.perf_counter()
            await receipt_check.after_call(loop, _call("write_file"), result)
            times.append((time.perf_counter() - started) * 1000)
        return statistics.median(times)

    made = tmp_path / "out.mp4"
    made.write_bytes(Path(__file__).read_bytes()[:0] + b"\x00\x00\x00\x10ftypisom\x00\x00\x00\x00" + _moov(4))
    nothing = run(measure(plain, 2000))
    one_file = run(measure(ToolResult("ok", files=[made], receipts=[r.file_written(made, mime=True, media=True)]), 200))
    print(f"\nreceipt cost: none {nothing * 1000:.1f} us, one media file {one_file:.2f} ms")
    assert nothing < 0.05 and one_file < 50


def _moov(seconds):
    import struct

    body = bytes(4) + struct.pack(">IIII", 0, 0, 1000, seconds * 1000) + bytes(80)
    mvhd = struct.pack(">I4s", 8 + len(body), b"mvhd") + body
    return struct.pack(">I4s", 8 + len(mvhd), b"moov") + mvhd


# --------------------------------------------------------------------------- #
# The final answer
# --------------------------------------------------------------------------- #

def _failed_turn():
    loop = _loop()
    result = ToolResult("Email sent to a@x.org", receipts=[r.message_sent("email", ["a@x.org"], refused={"a@x.org": "550"})])
    run(receipt_check.after_call(loop, _call(), result))
    loop.tool_log += [("send_email", result.ok), ("calendar_add_event", True)]   # a later call succeeded
    loop.tool_outputs += [result.output, "Appointment added"]
    return loop


def test_a_failed_receipt_stays_open_after_later_calls():
    assert [name for name, _ in failure_report.open_failures(_failed_turn())] == ["send_email"]


@pytest.mark.parametrize("answer", [
    "Fatto! Ho inviato l'email a Marco e ho segnato l'appuntamento.",
    "C'è stato un piccolo problema col calendario. L'email è stata inviata.",
    "Done: the email was sent and the meeting is in your calendar.",
])
def test_an_answer_that_tells_the_failed_action_as_done_is_not_a_told_failure(answer):
    assert [name for name, _ in failure_report.unreported(_failed_turn(), answer)] == ["send_email"]


@pytest.mark.parametrize("answer", [
    "L'appuntamento è segnato, ma l'email non è stata inviata: il server ha rifiutato l'indirizzo.",
    "The meeting is in the calendar. The email was not sent: the mail server refused the address.",
])
def test_an_answer_that_tells_the_failure_passes(answer):
    assert failure_report.unreported(_failed_turn(), answer) == []


def test_the_closing_line_names_the_evidence():
    loop = _failed_turn()
    failed = failure_report.untold(loop, "Fatto, email inviata.", failure_report.open_failures(loop))
    text = str(failure_report.closing(loop, "Fatto, email inviata.", failed))
    assert "send_email" in text and "550" in text
