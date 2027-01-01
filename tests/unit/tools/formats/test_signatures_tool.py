"""
The signature tools (engine/tools/formats/signatures.py): digital_signature (verify, extract into outputs without
overwriting, detached content, revocation only on request and confirmed), pec_mail (read, chain, extract),
pct_check, inspect_file / summarize_document, the upload description (on / off), the knowledge loader of signed
files, the legal-data mark, keyword-only selection with byte-identical unrelated prompts, settings defaults and a
ChatRunner turn.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from tests.support.samples.signature_samples import CF, cades, pec_message, signed_pdf

CONTENT = b"%PDF-1.4\n% atto di citazione\n"


def make_context(services, conversation_id="sig"):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit)


@pytest.fixture
def marks(monkeypatch):
    import engine.security.privacy.sensitive as sensitive

    found = []
    monkeypatch.setattr(sensitive, "mark_sensitive", lambda context, kind, source="": found.append((kind, source)))
    return found


def run(tool, arguments, context):
    return asyncio.run(tool.run(arguments, context))


def test_verify_and_extract_without_overwriting(services, tmp_path, marks):
    from engine.tools.formats.signatures import DigitalSignatureTool

    context = make_context(services)
    path = tmp_path / "citazione.pdf.p7m"
    original = cades(CONTENT, timestamp=True)
    path.write_bytes(original)
    verified = run(DigitalSignatureTool(), {"path": str(path)}, context)
    assert verified.ok and "ROSSI MARIO" in verified.output and "CAdES-T" in verified.output
    assert CF not in verified.output and "masked" in verified.output
    assert ("legal", "citazione.pdf.p7m") in marks
    shown = run(DigitalSignatureTool(), {"path": str(path), "show_identifiers": True}, context)
    assert CF in shown.output
    first = run(DigitalSignatureTool(), {"path": str(path), "action": "extract"}, context)
    second = run(DigitalSignatureTool(), {"path": str(path), "action": "extract"}, context)
    assert first.files[0].name == "citazione.pdf" and second.files[0].name == "citazione_2.pdf"
    assert first.files[0].read_bytes() == CONTENT and first.files[0].parent == context.workspace / "outputs"
    assert path.read_bytes() == original                                 # the signed file is never changed
    pdf = tmp_path / "firmato.pdf"
    pdf.write_bytes(signed_pdf())
    nothing = run(DigitalSignatureTool(), {"path": str(pdf), "action": "extract"}, context)
    assert nothing.output.startswith("Nothing to extract") and not nothing.files


def test_detached_content_argument(services, tmp_path, marks):
    from engine.tools.formats.signatures import DigitalSignatureTool

    (tmp_path / "doc.bin").write_bytes(CONTENT)
    (tmp_path / "firma.p7s").write_bytes(cades(CONTENT, detached=True))
    result = run(DigitalSignatureTool(), {"path": str(tmp_path / "firma.p7s"), "content": str(tmp_path / "doc.bin")},
                 make_context(services))
    assert "every signature and time-stamp matches" in result.output


def test_revocation_is_confirmed_and_never_runs_unless_asked(services, tmp_path, marks, monkeypatch):
    import engine.formats.signatures.revocation as revocation
    from engine.tools.formats.signatures import DigitalSignatureTool

    tool, context = DigitalSignatureTool(), make_context(services)
    path = tmp_path / "a.pdf.p7m"
    path.write_bytes(cades(CONTENT))
    assert not tool.requires_confirmation({"path": str(path)}, context)
    assert tool.requires_confirmation({"path": str(path), "check_revocation": True}, context)
    assert "internet" in tool.permission_summary({"path": str(path), "check_revocation": True})

    def no_network(timeout):
        raise AssertionError("network used without a request")

    monkeypatch.setattr(revocation, "http_fetch", no_network)
    assert "Revocation (CRL / OCSP) not checked" in run(tool, {"path": str(path)}, context).output
    asked = []
    monkeypatch.setattr(revocation, "http_fetch", lambda timeout: (lambda url, body, kind: asked.append(url) or b""))
    output = run(tool, {"path": str(path), "check_revocation": True}, context).output
    assert asked and "[not checked] revocation" in output


def test_pec_tool_read_chain_and_extract(services, tmp_path, marks):
    from engine.tools.formats.signatures import PecMailTool

    context = make_context(services)
    (tmp_path / "busta.eml").write_bytes(pec_message("posta-certificata"))
    (tmp_path / "acc.eml").write_bytes(pec_message("accettazione", include_original=False, own_id="<a@x>"))
    read = run(PecMailTool(), {"path": str(tmp_path / "busta.eml")}, context)
    assert "certified message (transport envelope)" in read.output and "Provider signature intact" in read.output
    chain = run(PecMailTool(), {"path": str(tmp_path)}, context)
    assert "2 PEC message(s) in 1 sending(s)" in chain.output
    extract = run(PecMailTool(), {"path": str(tmp_path / "busta.eml"), "action": "extract"}, context)
    assert extract.files[0].name == "atto.pdf.p7m" and extract.files[0].read_bytes() == b"%PDF-1.4 atto"
    assert marks and all(kind == "legal" for kind, _ in marks)


def test_pct_tool_and_inspect_file(services, tmp_path, marks):
    from engine.tools.files.inspect import InspectFileTool
    from engine.tools.formats.signatures import PctCheckTool
    from engine.tools.media.understanding import SummarizeDocumentTool

    context = make_context(services)
    folder = tmp_path / "busta"
    folder.mkdir()
    (folder / "Atto.pdf.p7m").write_bytes(cades(signed_pdf()))
    result = run(PctCheckTool(), {"path": str(folder)}, context)
    assert "Checklist of the basic technical requirements" in result.output and "not legal advice" in result.output
    (tmp_path / "x.pdf.p7m").write_bytes(cades(CONTENT))
    (tmp_path / "pec.eml").write_bytes(pec_message("accettazione", include_original=False))
    inspected = run(InspectFileTool(), {"path": str(tmp_path / "x.pdf.p7m")}, context)
    assert "CAdES / PKCS#7 signed file" in inspected.output and "ROSSI MARIO" in inspected.output
    assert "acceptance receipt" in run(InspectFileTool(), {"path": str(tmp_path / "pec.eml")}, context).output
    (tmp_path / "x.pdf.p7s").write_bytes(cades(CONTENT, detached=True))
    summary = run(SummarizeDocumentTool(), {"path": str(tmp_path / "x.pdf.p7s")}, context)
    assert "detached signature" in summary.output


def test_knowledge_loader_reads_the_signed_content(tmp_path):
    from engine.knowledge.loaders.documents import extractor_for, load_document_full

    path = tmp_path / "contratto.pdf.p7m"
    path.write_bytes(cades(signed_pdf("Contratto di locazione ad uso abitativo")))
    assert extractor_for(path).name == "signatures"
    document = load_document_full(path)
    assert document.sections[0].location == "signatures" and "ROSSI MARIO" in document.sections[0].text
    assert CF not in document.sections[0].text
    assert any("locazione" in section.text for section in document.sections[1:])
    assert document.extractor == "signatures+pypdf" and document.author == "ROSSI MARIO"


def test_upload_descriptions_unless_turned_off(services):
    from engine.api.routes.files.files import describe_signed_upload, upload_describers

    assert describe_signed_upload in upload_describers()
    conversation = services.conversations.create_conversation(model="m")
    info = services.files.save_bytes(conversation["id"], "atto.pdf.p7m", cades(CONTENT), origin="upload")
    described = asyncio.run(describe_signed_upload(services, info))
    assert described["description"].startswith("CAdES / PKCS#7 signed file (.p7m); content atto.pdf (PDF)")
    assert "signed by ROSSI MARIO" in described["description"] and described["description"].endswith("intact")
    pec = services.files.save_bytes(conversation["id"], "ricevuta.eml", pec_message("accettazione",
                                                                                   include_original=False),
                                    origin="upload")
    assert asyncio.run(describe_signed_upload(services, pec))["description"].startswith("PEC acceptance receipt")
    services.settings.signatures.describe_attachments = False
    other = services.files.save_bytes(conversation["id"], "again.pdf.p7m", cades(CONTENT), origin="upload")
    assert asyncio.run(describe_signed_upload(services, other)).get("description") in (None, "")


def test_settings_defaults():
    import yaml

    from engine.core.settings import PROJECT_ROOT, SignaturesSettings

    raw = yaml.safe_load((PROJECT_ROOT / "config" / "settings.yaml").read_text(encoding="utf-8"))
    assert raw["signatures"] == {"max_file_mb": 512, "trust_list_file": "", "revocation_timeout_s": 15,
                                 "pct_max_envelope_mb": 30, "max_listed": 50, "describe_attachments": True}
    assert SignaturesSettings().trust_list_file == "" and SignaturesSettings().pct_max_envelope_mb == 30
    text = (PROJECT_ROOT / "config" / "settings.yaml").read_text(encoding="utf-8")
    for name in NAMES:
        assert f"    {name}: auto" in text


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


NAMES = ("digital_signature", "pec_mail", "pct_check")


@pytest.mark.parametrize("text", ["scrivi una poesia sul mare", "add a timestamp column to the table",
                                  "sign me up for the newsletter", "write my e-mail signature", "what is 5 pct of 80?",
                                  "spiegami il processo penale"])
def test_unrelated_turns_send_byte_identical_tools(text):
    from engine.tools.framework.registry import ToolRegistry, default_tools

    with_tools = selected(ToolRegistry(), text, "c1")
    without = selected(ToolRegistry([t for t in default_tools() if t.name not in NAMES]), text, "c1")
    assert not set(NAMES) & {t.name for t in with_tools}
    assert json.dumps([t.schema() for t in with_tools]) == json.dumps([t.schema() for t in without])


@pytest.mark.parametrize(("text", "tool"), [("verifica la firma del file contratto.pdf.p7m", "digital_signature"),
                                             ("is this PDF digitally signed?", "digital_signature"),
                                             ("controlla la marca temporale", "digital_signature"),
                                             ("leggi la ricevuta di avvenuta consegna della PEC", "pec_mail"),
                                             ("ricostruisci la catena delle PEC in archivio", "pec_mail"),
                                             ("controlla la busta per il deposito telematico", "pct_check"),
                                             ("requisiti del processo civile telematico", "pct_check")])
def test_requests_naming_the_formats_get_the_tools(text, tool):
    from engine.tools.framework.registry import ToolRegistry

    assert tool in [t.name for t in selected(ToolRegistry(), text)]


def test_chat_turn_verifies_a_signed_file(services, tmp_path, marks):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, call, make_project, runner_with_small_model

    path = tmp_path / "atto.pdf.p7m"
    path.write_bytes(cades(CONTENT))
    runner, fake, _ = runner_with_small_model(services, make_project(tmp_path), enabled=False)

    async def select(*args, **kwargs):
        return [services.tools.get("digital_signature")]

    services.tool_selector.select = select

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        fake.scripts = [call("digital_signature", path=str(path)),
                        {"message": {"content": "Signed by Mario Rossi, intact."}, "done": True}]
        events = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL,
                                                                language="en", message="Who signed atto.pdf.p7m?")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation, events

    conversation, events = asyncio.run(scenario())
    assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
    tool_messages = [m for m in services.conversations.list_messages(conversation["id"]) if m["role"] == "tool"]
    assert "ROSSI MARIO" in tool_messages[0]["content"] and CF not in tool_messages[0]["content"]
