"""
engine/agents/loop/self_correction.py (SG-6): an earlier answer a later tool result contradicts is corrected. The
matcher (contradicted / consistent / another target), the final check, and two turns through the real ChatRunner with a
scripted model: turn 1 says it restarted nginx, turn 2 reads nginx inactive; the answer that corrects it stays as
written, the one that ignores it gets the code's closing line.
"""

from __future__ import annotations

from types import SimpleNamespace

from engine.agents.loop import self_correction as sc
from engine.agents.loop.claim_evidence import Evidence
from engine.agents.loop.past_claims import extract
from engine.tools.framework.base import Tool, ToolResult

SYSTEMD = ("● nginx.service - A high performance web server\n"
           "     Active: inactive (dead) since Thu 2026-12-17 10:02:11 CET; 1 day ago\n")


def _claims(text):
    return extract(text, "a1").claims


def test_contradicted_consistent_and_unrelated_target():
    claims = _claims("Ho riavviato il servizio nginx.")
    inactive = Evidence("service", "nginx", "inactive", "Active: inactive (dead)", "run_shell")
    assert [hit.claim.target for hit in sc.contradicted(claims, [inactive])] == ["nginx"]
    assert not sc.contradicted(claims, [Evidence("service", "nginx", "active", "Active: active", "run_shell")])
    assert not sc.contradicted(claims, [Evidence("service", "redis", "inactive", "Active: inactive", "run_shell")])
    counted = _claims("Il file src/app.py ha 80 righe.")
    assert sc.contradicted(counted, [Evidence("path", "/p/src/app.py", "count", "95 src/app.py", "run_shell", "95")])
    assert not sc.contradicted(counted, [Evidence("path", "/p/src/app.py", "count", "80 src/app.py", "run_shell",
                                                  "80")])


def test_an_answer_corrects_when_it_names_the_target_with_its_state_or_says_correction():
    hit = sc.contradicted(_claims("Ho riavviato nginx."),
                          [Evidence("service", "nginx", "inactive", "Active: inactive (dead)", "run_shell")])[0]
    assert sc.corrects("Ti devo una correzione: il servizio non risponde.", hit)
    assert sc.corrects("nginx risulta inattivo.", hit)
    assert sc.corrects("Actually nginx is not running.", hit)
    assert not sc.corrects("Ecco lo stato del servizio.", hit)
    assert not sc.corrects("nginx è il server web.", hit)


def _loop(messages, coding=False):
    services = SimpleNamespace(conversations=SimpleNamespace(list_messages=lambda cid: messages),
                               settings=SimpleNamespace(agent=SimpleNamespace(verified_results=True)))
    notes = []
    loop = SimpleNamespace(_config=SimpleNamespace(stream_to_user=True, coding=coding), _services=services,
                           _ctx=SimpleNamespace(conversation_id="c1", language="it"), add_note=notes.append,
                           _trace=SimpleNamespace(event=lambda *a, **k: None))
    return loop, notes


MESSAGES = [{"id": "u1", "role": "user", "content": "riavvia nginx"},
            {"id": "a1", "role": "assistant", "content": "Ho riavviato il servizio nginx, ora è attivo."},
            {"id": "u2", "role": "user", "content": "nginx risponde?"}]
STATUS = {"name": "run_shell", "arguments": {"command": "systemctl status nginx"}}


def test_after_call_notes_once_and_the_closing_line_quotes_both():
    loop, notes = _loop(MESSAGES)
    sc.after_call(loop, STATUS, ToolResult(SYSTEMD))
    sc.after_call(loop, STATUS, ToolResult(SYSTEMD))
    assert len(notes) == 1 and "Ho riavviato il servizio nginx, ora è attivo." in notes[0]
    assert "Active: inactive (dead)" in notes[0]
    owed = sc.owed(loop, "Ecco lo stato.")
    text = sc.closing(loop, "Ecco lo stato.", owed)
    assert text.startswith("Ecco lo stato.\n\nTi devo una correzione: prima ho scritto")
    assert "Active: inactive (dead)" in text and not sc.owed(loop, "Ecco lo stato.")


def test_nothing_without_claims_in_coding_turns_or_for_another_target():
    loop, notes = _loop(MESSAGES[:1] + MESSAGES[2:])
    sc.after_call(loop, STATUS, ToolResult(SYSTEMD))
    loop2, notes2 = _loop(MESSAGES, coding=True)
    sc.after_call(loop2, STATUS, ToolResult(SYSTEMD))
    loop3, notes3 = _loop(MESSAGES)
    sc.after_call(loop3, {"name": "run_shell", "arguments": {"command": "systemctl status redis"}},
                  ToolResult(SYSTEMD.replace("nginx", "redis")))
    assert notes == notes2 == notes3 == []


# --------------------------------------------------------------------------- #
# Two turns through the real ChatRunner
# --------------------------------------------------------------------------- #

class ServiceStatus(Tool):
    name, group, read_only = "service_status", "code", True
    description = "Shows a service's status."
    input_schema = {"type": "object", "properties": {"command": {"type": "string"}}}

    async def run(self, arguments, context):
        return ToolResult(SYSTEMD)


def _two_turns(services, second_answer):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.coding.verification.test_agent_loop_fixes import calls_of, drain, offline_runner, run

    runner, fake = offline_runner(services, [ServiceStatus()])

    async def scenario():
        cid = services.conversations.create_conversation(model="m-fixes")["id"]
        fake.scripts = [{"message": {"content": "Ho riavviato il servizio nginx, ora è attivo."}, "done": True}]
        await drain(runner.stream_turn(ChatTurnRequest(conversation_id=cid, message="riavvia nginx", model="m-fixes",
                                                       language="it")))
        fake.scripts = [calls_of(("service_status", {"command": "systemctl status nginx"})),
                        {"message": {"content": second_answer}, "done": True}]
        events = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=cid, message="nginx risponde?",
                                                                model="m-fixes", language="it")))
        return cid, events
    cid, events = run(scenario())
    assert events[-1]["type"] == "done"
    answers = [m["content"] for m in services.conversations.list_messages(cid) if m["role"] == "assistant"]
    return answers, fake


def test_a_scripted_turn_that_corrects_itself_stays_as_written(services):
    corrected = "Ti devo una correzione: nginx risulta inattivo (Active: inactive (dead))."
    answers, fake = _two_turns(services, corrected)
    assert answers[-1] == corrected
    notes = [str(m.get("content")) for m in fake.calls[-1] if "A correction is owed" in str(m.get("content"))]
    assert len(notes) == 1 and "Ho riavviato il servizio nginx" in notes[0]


def test_a_scripted_turn_that_ignores_it_ends_with_the_line(services):
    answers, fake = _two_turns(services, "Ecco lo stato del servizio.")
    assert answers[-1].startswith("Ecco lo stato del servizio.\n\nTi devo una correzione: prima ho scritto "
                                  "\"Ho riavviato il servizio nginx, ora è attivo.\"")
    assert "Active: inactive (dead)" in answers[-1]
