"""
The "psychology" domain agent in the framework (engine/domains/humanities/psychology/agent.py,
engine/domains/humanities/psychology/tools/):

  - the declaration is valid and built in; offered on its Italian / English triggers, the scale file names and
    "@psychology"; near-miss sentences with common words are not offered;
  - ChatRunner, multi-turn: an unrelated turn is byte-identical to agent.domain_agents off; a matching turn offers it
    with the same enum in every request; the next unrelated turn is back to identical;
  - access: never offered / run for a network user unless the owner listed them in psychology.professional_users;
    the tools refuse an unlisted network user; every user has their own cases;
  - a delegated run: its own tools (no delegation), the playbook with the gates and the risk protocol, a computed
    result;
  - the gates: no professional declaration = only psych_reference; no consent for a scope = no analysis; patient
    data refused with an online (cloud) model; consent, decisions, risk reviews and deletions ask for confirmation;
    patient data masked in CarlEgid's audit log; the chat marked as holding health data;
  - a whole session end to end: declare, consent, PHQ-9 with a risk item (alert + flag), criteria mapping with the
    risk screen, proposal, the professional's decision, trend, drafts, exports, delete to CarlEgid's trash;
  - dependencies: the install command per OS; psych_observe says "not installed", runs the sandboxed helper (mocked)
    and measures a voice recording.
"""

from __future__ import annotations

import asyncio
import json
import wave
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from tests.unit.agents.chat.test_agents_turns import first_request, setup, stable, stable_without_summary, this_turn
from tests.unit.domains.framework.test_framework_on_demand import _enum, _requests, _turn, _whole, fake_services
from tests.unit.agents.chat.test_workflow_examples import MODEL, call


@pytest.fixture(autouse=True)
def fresh_dependencies(monkeypatch):
    from engine.domains.framework import dependencies

    monkeypatch.delenv("CARLEGID_PSYCHOLOGY_KEY", raising=False)
    dependencies.clear_cache()
    yield
    dependencies.clear_cache()


def _agent():
    from engine.domains.framework import registry

    return registry.get("psychology")


def _prepare(services, tmp_path):
    """The case store key in the test folder (never the real ~/.config)."""
    services.settings.psychology.key_file = str(tmp_path / "keys" / "psychology.key")
    return services


def _context(services, restricted=False, model=MODEL, user_id=None):
    from engine.tools.framework.base import ToolContext

    events = []

    async def emit(event):
        events.append(event)

    conversation = services.conversations.create_conversation(model=MODEL, user_id=user_id)
    context = ToolContext(conversation_id=conversation["id"], model_name=model, services=services, emit=emit,
                          restricted=restricted, user_id=user_id)
    return context, events


def _run(tool, arguments, context):
    return asyncio.run(tool.run(arguments, context))


def _candidates(restricted=False, user_id=None, professionals=()):
    from engine.domains.framework import registry

    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]),
                               psychology=SimpleNamespace(professional_users=list(professionals)))
    return [c for c in registry.candidates(settings, restricted=restricted, user_id=user_id) if c.name == "psychology"]


# --------------------------------------------------------------------------- #
# Declaration and offering
# --------------------------------------------------------------------------- #

def test_declaration_valid_and_built_in():
    from engine.domains.framework import registry

    agent = _agent()
    assert "engine.domains.humanities.psychology.agent" in registry.BUILTIN_MODULES
    assert list(registry.BUILTIN_MODULES) == sorted(registry.BUILTIN_MODULES)
    assert agent is not None and registry.validate(agent) == [] and agent.owner_only and agent.online == ()
    tools = {factory().name: factory() for factory in agent.agent_tools}
    assert set(tools) == {"psych_reference", "psych_session", "psych_scale", "psych_criteria", "psych_risk",
                          "psych_observe", "psych_case"}
    assert agent.auto_tools == ("psych_reference",) and tools["psych_reference"].read_only
    assert all(not tool.read_only for name, tool in tools.items() if name != "psych_reference")
    assert all(tool.group == "health" for tool in tools.values()) and agent.main_tools == ()
    assert len(agent.description) < 160


@pytest.mark.parametrize("message", [
    "sono uno psicologo clinico, mi aiuti con la psicodiagnosi?", "calcola il PHQ-9 del mio paziente",
    "punteggio GAD-7 e formulazione del caso", "valuta il rischio suicidario dal colloquio clinico",
    "criteri ICD-11 per l'episodio depressivo", "esame dello stato mentale della seduta di oggi",
    "score this PCL-5", "map the transcript to DSM-5-TR criteria", "draft a case formulation",
    "suicide risk assessment for my patient", "differential diagnosis between bipolar disorder and adult ADHD",
    "I am a psychiatrist, write a referral letter"])
def test_triggers_offer_the_agent(message):
    from engine.domains.framework.on_demand import decide

    decision = asyncio.run(decide(fake_services(), _candidates(), message, files=[]))
    assert decision.names == ["psychology"] and decision.offered[0].reason == "trigger", message


@pytest.mark.parametrize("message", [
    "I feel a bit down today", "the audit log of the server", "che ansia questo esame!", "check the GAD of my car",
    "il paziente inglese è un bel film", "a depression on the weather map", "risk assessment of the project",
    "write a cover letter", "il colloquio di lavoro è domani", "the anxiety of the market", "format the 7 files"])
def test_near_misses_do_not_offer_it(message):
    from engine.domains.framework.on_demand import decide

    vectors = {}

    async def embed(model, texts):                       # orthogonal vectors: no similarity offer
        return [vectors.setdefault(t, [1.0 if i == len(vectors) % 8 else 0.0 for i in range(8)]) for t in texts]

    services = SimpleNamespace(settings=SimpleNamespace(memory=SimpleNamespace(embedding_model="emb")),
                               ollama=SimpleNamespace(embed=embed))
    assert asyncio.run(decide(services, _candidates(), message, files=[])).names == [], message


def test_file_names_mention_and_network_users():
    from engine.domains.framework.on_demand import decide

    for message, files in (("read it", ["phq9_export.csv"]), ("open GAD-7_results.xlsx please", []),
                           ("load SimpleTabulation-ICD-11-MMS-en.txt", [])):
        decision = asyncio.run(decide(fake_services(), _candidates(), message, files=files))
        assert decision.names == ["psychology"] and decision.offered[0].reason == "file", message
    assert asyncio.run(decide(fake_services(), _candidates(), "@psychology hi", files=[])).offered[0].reason == \
        "mention"
    assert _candidates(restricted=True, user_id="lan-user") == []
    assert _candidates(restricted=True, user_id="lan-user", professionals=["other"]) == []
    assert len(_candidates(restricted=True, user_id="lan-user", professionals=["lan-user"])) == 1


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def test_unrelated_turns_byte_identical_relevant_turns_offered(services, tmp_path, monkeypatch):
    from engine.domains.framework import registry

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"psychology"})

    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("search_code", "read_file", "write_file", "delegate_task")]

    services.tool_selector.select = select
    unrelated = "tell me about the history of rome please"
    services.settings.agent.domain_agents = False
    off_chat = services.conversations.create_conversation(model=MODEL)
    _turn(runner, fake, off_chat, unrelated)
    off = first_request(seen, 0)

    services.settings.agent.domain_agents = True
    chat = services.conversations.create_conversation(model=MODEL)
    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    plain = first_request(seen, start)
    ids = (off_chat["id"], chat["id"])
    assert plain["schemas"] == off["schemas"] and _whole(plain, *ids) == _whole(off, *ids)
    assert "psychology" not in _enum(plain)

    for message in ("calcola il PHQ-9 e la formulazione del caso", "open phq9_export.csv", "@psychology help"):
        start = len(seen)
        _turn(runner, fake, chat, message,
              scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
        requests = _requests(seen, start)
        assert len(requests) >= 2
        assert all("psychology" in _enum(r) for r in requests) and len({r["schemas"] for r in requests}) == 1
        notes = [[m["content"] for m in this_turn(r["messages"], message) if "## Agents available" in str(m.get("content"))]
                 for r in requests]
        assert all(n for n in notes) and len({n[-1] for n in notes}) == 1
        assert "- psychology: domain agent (Clinical Psychology): clinical psychology support" in notes[0][-1]

    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    after = first_request(seen, start)
    assert after["schemas"] == off["schemas"]
    assert stable_without_summary(after["messages"][0]["content"], *ids) == stable(off["messages"][0]["content"], *ids)
    assert "Agents available for this request" not in json.dumps(this_turn(after["messages"], unrelated))
    assert "psych_" not in json.dumps([r["schemas"] for r in seen])          # its tools never in the main loop


def test_network_user_never_runs_it_unless_listed(services, tmp_path):
    from engine.agents.specialists.specialist_runner import run_specialist
    from engine.domains.humanities.psychology.tools import PsychSessionTool

    _prepare(services, tmp_path)
    context, _ = _context(services, restricted=True, user_id="lan-user")
    report, _ = asyncio.run(run_specialist("psychology", "score a PHQ-9", context))
    assert report.startswith("Unknown agent")
    refused = _run(PsychSessionTool(), {"action": "status"}, context)
    assert not refused.ok and "reserved to the owner" in refused.output
    services.settings.psychology.professional_users = ["lan-user"]
    assert _run(PsychSessionTool(), {"action": "declare", "name": "Dr Verdi", "profession": "psychologist"},
                context).ok
    owner, _ = _context(services)
    status = _run(PsychSessionTool(), {"action": "status"}, owner)
    assert '"professional_declared_in_this_chat": false' in status.output        # the owner's store is separate


# --------------------------------------------------------------------------- #
# A delegated run
# --------------------------------------------------------------------------- #

def test_delegated_run_tools_playbook_and_computed_result(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _prepare(services, tmp_path)
    services.permissions.set_policy("psych_reference", "auto")
    context, _ = _context(services)
    start = len(seen)
    fake.scripts = [call("psych_reference", action="items", scale="phq9"),
                    {"message": {"content": "Here are the nine items."}, "done": True}]
    report, _ = asyncio.run(run_specialist("psychology", "give me the PHQ-9 questions for my patient", context))
    assert report == "Here are the nine items."
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    tools = set(first["tools"])
    assert {"psych_reference", "psych_session", "psych_scale", "psych_criteria", "psych_risk", "psych_observe",
            "psych_case", "read_file", "ask_user"} <= tools
    assert not tools & {"delegate_task", "delegate_parallel", "find_tools"}
    system = first["messages"][0]["content"]
    assert 'You are CarlEgid\'s "Clinical Psychology" agent' in system
    assert "## Method (Clinical Psychology)" in system and "## Risk protocol" in system
    assert "DSM-5-TR ONLY from the professional's licensed copy" in system.replace("\n   ", " ")
    report = system.split("## Tools on this computer")[-1]                          # the dependency report:
    assert "## Tools on this computer" in system and (                              # the missing tools only
        "cryptography (AES-GCM)" in report or "optional tool" in report)
    result = json.dumps(second["messages"], ensure_ascii=False)
    assert "Little interest or pleasure in doing things" in result and "Nearly every day" in result


def test_audit_log_never_keeps_patient_data(services, tmp_path, monkeypatch):
    """CarlEgid's general audit log: arguments masked, results withheld (the case store has its own encrypted log)."""
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _prepare(services, tmp_path)
    services.permissions.set_policy("psych_session", "auto")
    context, _ = _context(services)
    declare = {"action": "declare", "name": "Dr Mario Rossi", "profession": "psychiatrist"}
    fake.scripts = [{"message": {"content": "", "tool_calls": [{"function": {"name": "psych_session",
                                                                          "arguments": declare}}]}, "done": True},
                    {"message": {"content": "Declared."}, "done": True}]
    asyncio.run(run_specialist("psychology", "I am Dr Mario Rossi, psychiatrist", context))
    rows = [r for r in services.audit.list(None) if r["tool"] == "psych_session"]
    assert rows and rows[0]["outcome"] == "ok" and rows[0]["summary"] == "result withheld: health data"
    assert "Rossi" not in json.dumps(rows) and json.loads(rows[0]["arguments"])["action"] == "declare"


# --------------------------------------------------------------------------- #
# Gates and safety
# --------------------------------------------------------------------------- #

def test_without_declaration_only_reference(services, tmp_path):
    from engine.domains.humanities.psychology.tools import PsychCriteriaTool, PsychReferenceTool, PsychScaleTool

    _prepare(services, tmp_path)
    context, _ = _context(services)
    refused = _run(PsychScaleTool(), {"scale": "phq9", "answers": [0] * 9}, context)
    assert not refused.ok and "no professional declaration in this chat" in refused.output
    assert "psychoeducation" in refused.output
    assert not _run(PsychCriteriaTool(), {"action": "map", "case": "x"}, context).ok
    assert _run(PsychReferenceTool(), {"action": "scales"}, context).ok
    assert _run(PsychReferenceTool(), {"action": "icd11", "query": "anxiety"}, context).ok


def test_cloud_models_never_get_patient_data(services, tmp_path):
    from engine.domains.humanities.psychology.tools import PsychReferenceTool, PsychSessionTool, online_model

    _prepare(services, tmp_path)
    context, _ = _context(services, model="gpt-oss:120b-cloud")
    refused = _run(PsychSessionTool(), {"action": "declare", "name": "Dr A", "profession": "psychologist"}, context)
    assert not refused.ok and "never sent to an online model" in refused.output
    assert _run(PsychReferenceTool(), {"action": "scales"}, context).ok                # no patient data there
    assert online_model("deepseek-v3.1:671b-cloud") and not online_model("qwen3:8b")
    services.settings.ollama.base_url = "https://ollama.example.com"          # a model server elsewhere
    remote, _ = _context(services, model="qwen3:8b")
    refused = _run(PsychSessionTool(), {"action": "declare", "name": "Dr A", "profession": "psychologist"}, remote)
    assert not refused.ok and "never sent to an online model" in refused.output and "ollama.example.com" in refused.output


def test_confirmations_and_masked_audit_arguments(services):
    from engine.domains.humanities.psychology.tools import PsychReferenceTool, PsychScaleTool, PsychSessionTool

    tool = PsychSessionTool()
    context = SimpleNamespace()
    for action in ("consent", "decide", "risk_review", "delete_case"):
        assert tool.requires_confirmation({"action": action}, context)
        assert tool.permission_summary({"action": action, "scope": ["video"]})
    for action in ("status", "declare", "retention", "audit"):
        assert not tool.requires_confirmation({"action": action}, context)
    masked = PsychScaleTool().redact_arguments({"scale": "phq9", "case": "abc", "answers": [3] * 9,
                                                "path": "/home/u/Mario_Rossi.csv"}, context)
    assert masked == {"scale": "phq9", "case": "abc", "answers": "[health data: not logged]",
                      "path": "[health data: not logged]"}
    assert PsychReferenceTool().redact_arguments({"action": "items"}, context) is None


def _session(services, tmp_path, scope=("conversation", "transcripts", "questionnaires")):
    from engine.domains.humanities.psychology.tools import PsychSessionTool

    _prepare(services, tmp_path)
    context, events = _context(services)
    tool = PsychSessionTool()
    declared = _run(tool, {"action": "declare", "name": "Dr Rossi", "profession": "psychologist",
                           "registration": "OPL 1234"}, context)
    assert declared.ok and "Medical Device Regulation" in declared.output and "AI Act" in declared.output
    created = _run(tool, {"action": "consent", "label": "Patient A", "scope": list(scope), "retention_days": 365},
                   context)
    assert created.ok
    case_id = created.output.split("Case ", 1)[1].split(" ", 1)[0]
    return context, events, case_id


def test_consent_scope_is_enforced(services, tmp_path):
    from engine.formats.health.privacy import health_data_marked
    from engine.domains.humanities.psychology.tools import PsychObserveTool, PsychScaleTool

    context, _, case_id = _session(services, tmp_path, scope=("conversation",))
    refused = _run(PsychScaleTool(), {"scale": "gad7", "case": case_id, "answers": [0] * 7}, context)
    assert not refused.ok and "does not cover 'questionnaires'" in refused.output
    video = tmp_path / "session.mp4"
    video.write_bytes(b"\x00" * 64)
    refused = _run(PsychObserveTool(), {"case": case_id, "path": str(video)}, context)
    assert not refused.ok and "does not cover 'video'" in refused.output and "no analysis without consent" in \
        refused.output
    assert health_data_marked(context.conversation_id)


# --------------------------------------------------------------------------- #
# A whole session
# --------------------------------------------------------------------------- #

TRANSCRIPT = """Clinician: How have you been?
Patient: I have felt down almost every day for two months.
Patient: I don't enjoy football anymore and sometimes I think I would be better off dead.
Clinician: Do you sleep well?
"""


def test_whole_session_end_to_end(services, tmp_path):
    from engine.storage.trash import Trash
    from engine.domains.humanities.psychology.tools import (PsychCaseTool, PsychCriteriaTool, PsychRiskTool, PsychScaleTool,
                                               PsychSessionTool)

    context, _, case_id = _session(services, tmp_path)
    # PHQ-9 with item 9 above zero: alert with the emergency numbers, the session flagged
    scored = _run(PsychScaleTool(), {"scale": "phq9", "case": case_id, "answers": [2, 3, 2, 2, 1, 2, 1, 1, 1]},
                  context)
    assert scored.ok and scored.output.startswith("RISK ALERT") and "Telefono Amico" in scored.output
    assert '"total": 15' in scored.output and "moderately severe" in scored.output
    assert "does not replace the professional's clinical judgement" in scored.output
    # a questionnaire export (REDCap-like CSV)
    export = tmp_path / "gad7_export.csv"
    export.write_text("record_id;g1;g2;g3;g4;g5;g6;g7\n1;1;1;2;1;0;1;0\n", encoding="utf-8")
    from_file = _run(PsychScaleTool(), {"scale": "gad7", "case": case_id, "path": str(export),
                                        "columns": [f"g{i}" for i in range(1, 8)], "row": 0}, context)
    assert from_file.ok and '"total": 6' in from_file.output
    # criteria mapping on the transcript: verbatim quotes, the risk screen of the patient's words
    transcript = tmp_path / "session_1.txt"
    transcript.write_text(TRANSCRIPT, encoding="utf-8")
    mapped = _run(PsychCriteriaTool(), {
        "action": "map", "case": case_id, "transcript": str(transcript), "source": "icd11",
        "clinician_speakers": ["Clinician"],
        "criteria": [{"id": "mood", "status": "met", "evidence": ["felt down almost every day"]},
                     {"id": "interest", "status": "met", "evidence": ["I don't enjoy football anymore"]},
                     {"id": "sleep", "status": "met", "evidence": ["I sleep badly"]}],
        "rule": {"min_met": 2, "required_any": ["mood", "interest"], "duration_required_weeks": 2,
                 "duration_observed_weeks": 8}}, context)
    assert mapped.ok and '"outcome": "threshold reached"' in mapped.output
    assert '"status": "met_unverified"' in mapped.output and "better off dead" in mapped.output
    refused = _run(PsychCriteriaTool(), {"action": "map", "case": case_id, "text": TRANSCRIPT, "source": "dsm5tr"},
                   context)
    assert not refused.ok and "never bundled" in refused.output
    # a proposal, then the professional's decision
    proposed = _run(PsychCriteriaTool(), {"action": "propose", "case": case_id, "code": "6A70",
                                          "title": "Single episode depressive disorder", "confidence": "moderate",
                                          "differentials": ["6B43 Adjustment disorder"]}, context)
    assert proposed.ok and proposed.output.startswith("PROPOSED")
    proposal_id = proposed.output.split("id ", 1)[1].split(")", 1)[0]
    session = PsychSessionTool()
    assert _run(session, {"action": "decide", "case": case_id, "proposal": proposal_id, "decision": "confirmed"},
                context).ok
    # risk flags stay open until the professional's own review
    screened = _run(PsychRiskTool(), {"case": case_id, "text": "Patient: I have been cutting myself"}, context)
    assert "self-harm" in screened.output and "flag" in screened.output
    status = json.loads(_run(session, {"action": "status"}, context).output.split("\n\n")[0])
    assert status["cases"][0]["open_risk_flags"] == 3
    summary = _run(PsychCaseTool(), {"action": "summary", "case": case_id}, context).output
    flags = json.loads(summary.split("\n\nDecision support")[0])["sessions"][context.conversation_id]["risk"]
    assert not _run(session, {"action": "risk_review", "case": case_id, "flag": flags[0]["id"]}, context).ok
    assert _run(session, {"action": "risk_review", "case": case_id, "flag": flags[0]["id"],
                          "text": "assessed: passive ideation, no plan; safety plan"}, context).ok
    # outputs: trend chart, drafts, exports (in the chat's outputs folder)
    trend = _run(PsychCaseTool(), {"action": "trend", "case": case_id}, context)
    assert trend.ok and trend.files[0].suffix == ".svg"
    draft = _run(PsychCaseTool(), {"action": "report", "case": case_id, "kind": "formulation", "format": "docx",
                                   "sections": {"Presenting problem": "Low mood after a job loss."}}, context)
    assert draft.ok and draft.files[0].suffix == ".docx" and "confirmed by the professional" in draft.output
    research = _run(PsychCaseTool(), {"action": "export", "export": "research"}, context)
    csv_text = research.files[0].read_text(encoding="utf-8")
    assert research.ok and "Patient A" not in csv_text and case_id not in csv_text and "P001" in csv_text
    fhir = _run(PsychCaseTool(), {"action": "export", "export": "fhir", "case": case_id}, context)
    assert json.loads(fhir.files[0].read_text(encoding="utf-8"))["entry"][0]["resource"]["code"]["coding"][0][
        "code"] == "44261-6"
    assert all(f.parent == context.workspace / "outputs" for f in trend.files + draft.files + research.files)
    # the encrypted audit log (no clinical content), then deletion to CarlEgid's trash only
    audit = _run(session, {"action": "audit"}, context).output
    assert "professional declared" in audit and "proposal confirmed" in audit and "better off dead" not in audit
    case_file = Path(services.settings.paths.data_dir) / "psychology" / "owner" / f"case_{case_id}.enc"
    assert case_file.exists() and b"Patient A" not in case_file.read_bytes()
    deleted = _run(session, {"action": "delete_case", "case": case_id}, context)
    assert deleted.ok and not case_file.exists()
    assert any(e["original"] == str(case_file.resolve()) for e in Trash.for_services(services).list())


# --------------------------------------------------------------------------- #
# Dependencies and observation
# --------------------------------------------------------------------------- #

def test_missing_messages_per_os():
    from engine.domains.framework import dependencies

    for dep in _agent().dependencies:
        for os_name in ("linux", "windows", "macos"):
            text = dependencies.missing_message(dep, os_name)
            command = dependencies.install_command(dep, os_name)
            assert command and f"`{command}`" in text and "Do not install it yourself" in text and dep.licence in text
    deps = {d.key: d for d in _agent().dependencies}
    assert dependencies.install_command(deps["ffmpeg"], "windows") == "winget install Gyan.FFmpeg"
    assert dependencies.install_command(deps["ffmpeg"], "macos") == "brew install ffmpeg"
    assert "pip install mediapipe" in dependencies.install_command(deps["mediapipe"], "linux")
    assert not deps["cryptography"].optional


def test_observe_says_not_installed(services, tmp_path, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.humanities.psychology.tools import PsychObserveTool

    context, _, case_id = _session(services, tmp_path, scope=("video",))
    monkeypatch.setattr(dependencies, "_agent_modules", lambda python, names: frozenset({"cv2"}))
    video = tmp_path / "session.mp4"
    video.write_bytes(b"\x00" * 64)
    result = _run(PsychObserveTool(), {"case": case_id, "path": str(video)}, context)
    assert not result.ok and "MediaPipe Pose + Face Mesh (Python) is not installed" in result.output
    assert "pip install mediapipe" in result.output


def test_observe_runs_the_sandboxed_helper_and_measures(services, tmp_path, monkeypatch):
    """MediaPipe mocked: the sandboxed helper's run writes synthetic landmarks."""
    from engine.domains.framework import dependencies
    from engine.tools.code import python_session as python_session_tools
    from engine.sandbox import core as sandbox
    from engine.domains.humanities.psychology.tools import PsychObserveTool
    from tests.unit.domains.humanities.psychology.test_psychology_engine import _frames

    context, _, case_id = _session(services, tmp_path, scope=("video",))
    monkeypatch.setattr(dependencies, "_agent_modules", lambda python, names: frozenset({"cv2", "mediapipe"}))
    seen = {}

    def plan_for(context, **kwargs):
        seen["plan"] = kwargs
        return SimpleNamespace()

    async def run_sandboxed(plan, command, cwd, timeout_s, **kwargs):
        seen["command"] = command
        Path(command[4]).write_text(json.dumps({"fps": 15, "frames": _frames()}), encoding="utf-8")
        return SimpleNamespace(output='CARLEGID_OBSERVE_RESULT {"frames": 300}', exit_reason="", code=0)

    monkeypatch.setattr(sandbox.plan, "plan_for", plan_for)
    monkeypatch.setattr(sandbox.runner, "run_sandboxed", run_sandboxed)
    monkeypatch.setattr(python_session_tools, "python_prefix", lambda python: Path("/usr"))
    video = tmp_path / "session.mp4"
    video.write_bytes(b"\x00" * 64)
    result = _run(PsychObserveTool(), {"case": case_id, "path": str(video)}, context)
    assert result.ok and seen["plan"]["network"] is False and seen["command"][2].endswith("psychology_observe.py")
    data = json.loads(result.output.split("\nObservation ")[0])
    assert data["video"]["periodic_movements"][0]["body_part"] == "right hand"
    assert not Path(seen["command"][4]).exists()                    # the landmark file is removed
    # the sandbox writes only into a fresh scratch folder of CarlEgid (removed), never the user's scripts folder
    writable = seen["plan"]["writable"][0]
    assert writable != context.workspace / "scripts" and not writable.exists()
    assert "never a diagnosis from the face or the voice" in result.output


def test_observe_voice_conversion_never_touches_the_users_scripts(services, tmp_path, monkeypatch):
    from engine.domains.humanities.psychology import observation
    from engine.domains.humanities.psychology.tools import PsychObserveTool

    context, _, case_id = _session(services, tmp_path, scope=("audio",))
    recording = tmp_path / "session.m4a"
    recording.write_bytes(b"m4a")
    used = []

    def to_wav(path, scratch):
        used.append(scratch)
        raise ValueError("FFmpeg not installed here")

    monkeypatch.setattr(observation, "to_wav", to_wav)
    result = _run(PsychObserveTool(), {"case": case_id, "path": str(recording)}, context)
    assert not result.ok
    assert used and used[0] != context.workspace / "scripts" and not used[0].exists()


def test_observe_voice_recording(services, tmp_path, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.humanities.psychology.tools import PsychObserveTool

    context, _, case_id = _session(services, tmp_path, scope=("audio",))
    monkeypatch.setattr(dependencies, "_engine_module", lambda name: name != "parselmouth")
    rate, seconds = 16000, 6
    t = np.arange(rate * seconds) / rate
    signal = np.where((t % 2) < 1.4, 0.3 * np.sin(2 * np.pi * 180 * t), 0.0005 * np.sin(2 * np.pi * 50 * t))
    recording = tmp_path / "session.wav"
    with wave.open(str(recording), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes((signal * 32767).astype("<i2").tobytes())
    result = _run(PsychObserveTool(), {"case": case_id, "path": str(recording), "words": 30}, context)
    assert result.ok and recording.exists()
    voice = json.loads(result.output.split("\nObservation ")[0])["voice"]
    assert voice["pauses"] == 2 and voice["words_per_minute_total"] == 300.0
    assert voice["pitch_and_loudness_praat"].startswith("not measured")


def test_questionnaire_workbook_is_closed_after_reading(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    from engine.domains.humanities.psychology import tools as psychology_tools

    path = tmp_path / "answers.xlsx"
    book = openpyxl.Workbook()
    book.active.append(["q1", "q2"])
    book.active.append([1, 2])
    book.save(path)
    closed = []
    real = openpyxl.load_workbook

    def tracking(*args, **kwargs):
        workbook = real(*args, **kwargs)
        original = workbook.close
        workbook.close = lambda: (closed.append(True), original())[1]
        return workbook

    import unittest.mock
    with unittest.mock.patch("openpyxl.load_workbook", tracking):
        rows = psychology_tools._table_rows(path)
    assert rows == [{"q1": 1, "q2": 2}] and closed == [True]
