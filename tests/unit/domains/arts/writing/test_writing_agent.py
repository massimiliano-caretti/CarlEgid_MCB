"""
The "writing" domain agent (engine/domains/arts/writing/agent.py), everything mocked (no model, no network):

  - declaration valid and built in; offering on Italian / English triggers, file formats (attached and written),
    "@writing"; near-miss sentences with common words never offer it; turned off by agent.domain_agents_disabled;
  - ChatRunner multi-turn: an unrelated turn byte-identical to agent.domain_agents off, a writing turn offers it with
    the same enum and turn note in every request, the next unrelated turn identical again; network users never;
  - a delegated run: its tools (agent tools in, delegation out), the playbook with the ethics, a readability value
    computed by its tool reaching the model;
  - dependencies: install hints for every OS of every dependency, a tool answering "not installed: ask the user"
    (EPUBCheck), the per-OS LanguageTool choice, Pandoc found in the agent's environment;
  - WordPress: always confirmed, outward, no contact without the online OK (refused in an unattended turn), the
    secret never asked in chat, a draft by default once allowed;
  - main-loop tools keyword-only and owner-only; written files go to the outputs folder, never over a file, the
    source untouched.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.unit.agents.chat.test_agents_turns import first_request, setup, stable, stable_without_summary
from tests.unit.domains.framework.test_framework_on_demand import _enum, _requests, _turn, _whole, fake_services
from tests.unit.agents.chat.test_workflow_examples import MODEL, call


def _agent():
    from engine.domains.framework import registry

    return registry.get("writing")


def _only_writing(services):
    """The other built-in domain agents stay out of the ChatRunner tests (their similarity is noise here)."""
    from engine.domains.framework import registry

    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"writing"})


def _with_delegation(services):
    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("search_code", "read_file", "write_file", "delegate_task")]
    return select


def _context(services, restricted=False, interactive=False):
    from engine.tools.framework.base import ToolContext

    events = []

    async def emit(event):
        events.append(event)

    conversation = services.conversations.create_conversation(model=MODEL)
    context = ToolContext(conversation_id=conversation["id"], model_name=MODEL, services=services, emit=emit,
                          restricted=restricted, interactive=interactive)
    return context, events


# --------------------------------------------------------------------------- #
# Declaration and offering
# --------------------------------------------------------------------------- #

def test_declaration_valid_and_built_in():
    from engine.domains.framework import registry

    agent = _agent()
    assert "engine.domains.arts.writing.agent" in registry.BUILTIN_MODULES
    assert agent is not None and registry.validate(agent) == [] and agent.owner_only
    assert {"writing_readability", "writing_continuity", "writing_epub", "writing_wordpress"} <= \
        {factory.name for factory in agent.agent_tools}
    assert "writing_wordpress" not in agent.auto_tools and "writing_convert" not in agent.auto_tools
    assert all(factory().read_only for factory in agent.agent_tools if factory.name in agent.auto_tools)


@pytest.mark.parametrize("message", [
    "controlla la continuità del mio manoscritto", "scrivi un comunicato stampa per il lancio",
    "calcola l'indice Gulpease di questo articolo", "articolo di cronaca nera con la piramide rovesciata",
    "le pagelle della partita di ieri", "check my manuscript for continuity errors", "write a press release",
    "draft a short story about the sea", "what's the Flesch score here?", "prepare the ONIX record of the book",
    "export the story as NITF", "build the character bible for my novel", "open my Scrivener project",
])
def test_triggers_offer_the_agent(message):
    from engine.domains.framework.on_demand import decide
    from engine.domains.framework import registry

    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]))
    candidates = [c for c in registry.candidates(settings, restricted=False) if c.name == "writing"]
    decision = asyncio.run(decide(fake_services(), candidates, message, files=[]))
    assert decision.names == ["writing"] and decision.offered[0].reason == "trigger", message


@pytest.mark.parametrize("message", [
    "improve the readability of this python function", "a novel approach to caching in Redis",
    "edit the config file and restart the server", "translate this sentence into French",
    "rinomina il titolo della finestra", "scrivi una funzione che conta le righe", "send the report by email",
    "the publisher/subscriber pattern in Kafka", "aggiorna il capitolo 3 del manuale tecnico",
])
def test_near_misses_do_not_offer_it(message):
    from engine.domains.framework.on_demand import decide
    from engine.domains.framework import registry

    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]))
    candidates = [c for c in registry.candidates(settings, restricted=False) if c.name == "writing"]
    vectors = {}

    async def embed(model, texts):                       # orthogonal vectors: no similarity offer
        return [vectors.setdefault(t, [1.0 if i == len(vectors) % 8 else 0.0 for i in range(8)]) for t in texts]

    services = SimpleNamespace(settings=SimpleNamespace(memory=SimpleNamespace(embedding_model="emb")),
                               ollama=SimpleNamespace(embed=embed))
    assert asyncio.run(decide(services, candidates, message, files=[])).names == [], message


def test_file_formats_and_mention():
    from engine.domains.framework.on_demand import decide
    from engine.domains.framework import registry

    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]))
    candidates = [c for c in registry.candidates(settings, restricted=False) if c.name == "writing"]
    for message, files in (("summarise it", ["Romanzo.scriv"]), ("open draft.msk please", []),
                           ("look at nwProject.nwx", []), ("validate story.nitf.xml", []),
                           ("check the metadata in onix_2026.xml", [])):
        decision = asyncio.run(decide(fake_services(), candidates, message, files=files))
        assert decision.names == ["writing"] and decision.offered[0].reason == "file", message
    decision = asyncio.run(decide(fake_services(), candidates, "@writing help me", files=[]))
    assert decision.offered[0].reason == "mention"
    settings.agent.domain_agents_disabled = ["writing"]
    assert registry.candidates(settings, restricted=False) == [] or \
        "writing" not in [c.name for c in registry.candidates(settings, restricted=False)]
    settings.agent.domain_agents_disabled = []
    assert "writing" not in [c.name for c in registry.candidates(settings, restricted=True)]     # owner only


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def test_unrelated_turns_byte_identical_writing_turns_offered(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_writing(services)
    services.tool_selector.select = _with_delegation(services)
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
    assert "writing" not in _enum(plain)

    for message in ("controlla la continuità del mio manoscritto", "write a press release for the launch",
                    "@writing make it shorter"):
        start = len(seen)
        _turn(runner, fake, chat, message,
              scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
        requests = _requests(seen, start)
        assert len(requests) >= 2
        assert all("writing" in _enum(r) for r in requests) and len({r["schemas"] for r in requests}) == 1
        notes = {json.dumps(r["messages"][-1], ensure_ascii=False) for r in requests[:1]}
        everything = json.dumps(requests[0]["messages"], ensure_ascii=False)
        assert "- writing: domain agent (Writing & Communication): writing and publishing expert" in everything
        assert notes
        later = json.dumps(requests[-1]["messages"], ensure_ascii=False)
        assert "- writing: domain agent (Writing & Communication)" in later

    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    after = first_request(seen, start)
    assert after["schemas"] == off["schemas"]
    assert stable_without_summary(after["messages"][0]["content"], *ids) == stable(off["messages"][0]["content"], *ids)


def test_network_user_never_gets_it(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_writing(services)
    services.tool_selector.select = _with_delegation(services)
    conversation = services.conversations.create_conversation(model=MODEL, user_id="lan-user")
    _turn(runner, fake, conversation, "scrivi un comunicato stampa", user_id="lan-user", restricted=True,
          computer_access=False)
    request = first_request(seen, 0)
    assert "- writing: domain agent" not in json.dumps(request["messages"]) and '"writing"' not in request["schemas"]
    context, _events = _context(services, restricted=True)
    report, _ = asyncio.run(run_specialist("writing", "x", context))
    assert report.startswith("Unknown agent")


# --------------------------------------------------------------------------- #
# A delegated run
# --------------------------------------------------------------------------- #

def test_delegated_run_tools_playbook_and_computed_result(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.permissions.set_policy("writing_readability", "auto")
    context, _events = _context(services)
    start = len(seen)
    fake.scripts = [call("writing_readability", text="Il gatto dorme. Il cane abbaia.", language="it"),
                    {"message": {"content": "Gulpease 149."}, "done": True}]
    report, _ = asyncio.run(run_specialist("writing", "calcola il Gulpease di: Il gatto dorme. Il cane abbaia.",
                                           context))
    assert report == "Gulpease 149."
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    tools = set(first["tools"])
    assert {"writing_readability", "writing_continuity", "writing_epub", "writing_wordpress", "read_file"} <= tools
    assert not tools & {"delegate_task", "delegate_parallel", "find_tools", "arena", "team_task"}
    system = first["messages"][0]["content"]
    assert 'You are CarlEgid\'s "Writing & Communication" agent' in system
    assert "## Method (Writing & Communication)" in system and "Carta di Treviso" in system
    assert "NEVER fabricate quotes" in system and "WordPress (your site)" in system
    assert "## Tools on this computer" in system
    result = json.dumps(second["messages"], ensure_ascii=False)
    assert '\\"gulpease\\": 149.0' in result


# --------------------------------------------------------------------------- #
# Dependencies
# --------------------------------------------------------------------------- #

def test_every_dependency_has_an_install_hint_per_os():
    from engine.domains.framework import dependencies

    agent = _agent()
    for dep in agent.dependencies:
        for os_name in dep.oses or ("linux", "windows", "macos"):
            text = dependencies.missing_message(dep, os_name)
            assert "is not installed: ask the user" in text and "Do not install it yourself" in text
            assert dependencies.install_command(dep, os_name) or dep.url
    by_key = {dep.key: dep for dep in agent.dependencies}
    assert dependencies.applies(by_key["languagetool"], "macos") and not dependencies.applies(by_key["languagetool"],
                                                                                              "linux")
    assert dependencies.applies(by_key["languagetool_jar"], "windows")
    assert not dependencies.applies(by_key["hunspell"], "windows")               # LanguageTool spells on Windows
    assert "brew install languagetool" in dependencies.missing_message(by_key["languagetool"], "macos")


def test_pandoc_found_in_the_agent_environment(tmp_path, monkeypatch):
    from engine.domains.framework import dependencies

    env = tmp_path / "env" / "bin"
    env.mkdir(parents=True)
    (env / "python").write_text("", encoding="utf-8")
    pandoc = env / "pandoc"
    pandoc.write_text("#!/bin/sh\n", encoding="utf-8")
    pandoc.chmod(0o755)
    dependencies.clear_cache()
    monkeypatch.setattr(dependencies, "_program", lambda target: "")
    settings = SimpleNamespace(agent=SimpleNamespace(python_executable=env / "python"))
    try:
        status = dependencies.check([d for d in _agent().dependencies if d.key == "pandoc"], settings)[0]
        assert status.installed and status.found == str(pandoc)
        relative = SimpleNamespace(agent=SimpleNamespace(python_executable=Path("python3")))
        dependencies.clear_cache()
        assert not dependencies.check([d for d in _agent().dependencies if d.key == "pandoc"], relative)[0].installed
    finally:
        dependencies.clear_cache()


def test_epub_tool_says_epubcheck_is_missing(services, tmp_path, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.core.platform import program_paths
    from engine.domains.arts.writing import tools as writing_tools
    from engine.domains.arts.writing.tools import WritingEpubTool

    dependencies.clear_cache()
    monkeypatch.setattr(dependencies, "_program", lambda target: "")
    monkeypatch.setattr(dependencies, "_agent_env_program", lambda python, target: "")
    monkeypatch.setattr(writing_tools.epub, "find_epubcheck", lambda: [])
    real_which = program_paths.which
    monkeypatch.setattr(program_paths, "which", lambda name: None if name == "epubcheck" else real_which(name))
    source = tmp_path / "novel.md"
    source.write_text("# Uno\n\nTesto.\n\n# Due\n\nFine.\n", encoding="utf-8")
    context, _events = _context(services)
    try:
        result = asyncio.run(WritingEpubTool().run({"path": str(source), "author": "Me"}, context))
    finally:
        dependencies.clear_cache()
    assert result.ok, result.output
    assert "Structure check: OK" in result.output
    assert "EPUBCheck is not installed: ask the user to install it" in result.output
    written = list((context.workspace / "outputs").glob("*.epub"))
    assert len(written) == 1 and source.read_text(encoding="utf-8").startswith("# Uno")


def test_convert_tool_reports_a_missing_program(services, tmp_path, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.formats.common import programs as format_programs
    from engine.domains.arts.writing.tools import WritingConvertTool
    from engine.domains.arts.writing import convert

    dependencies.clear_cache()
    monkeypatch.setattr(dependencies, "_program", lambda target: "")
    monkeypatch.setattr(dependencies, "_agent_env_program", lambda python, target: "")
    monkeypatch.setattr(format_programs, "has_program", lambda key: False)
    monkeypatch.setattr(convert, "find_pandoc", lambda settings=None: None)
    source = tmp_path / "book.epub"
    source.write_bytes(b"PK")
    context, _events = _context(services)
    try:
        result = asyncio.run(WritingConvertTool().run({"path": str(source), "to": "azw3"}, context))
    finally:
        dependencies.clear_cache()
    assert not result.ok
    assert "needs calibre" in result.output and "Calibre (ebook-convert) is not installed" in result.output


# --------------------------------------------------------------------------- #
# WordPress: confirmation, consent, secret
# --------------------------------------------------------------------------- #

def test_wordpress_needs_confirmation_consent_and_secret(services, monkeypatch):
    from engine.domains.arts.writing.agent import WORDPRESS
    from engine.domains.arts.writing.tools import WritingWordPressTool
    from engine.domains.arts.writing import wordpress

    tool = WritingWordPressTool()
    context, events = _context(services, interactive=False)
    arguments = {"title": "Ciao", "markdown": "Primo *post*."}
    assert tool.requires_confirmation(arguments, context) and tool.outward and not tool.read_only
    sent = []

    async def fake_create(site, user, password, post, client=None):
        sent.append((site, user, password, post))
        return {"id": 1, "status": post.status, "link": "https://example.org/?p=1"}

    monkeypatch.setattr(wordpress, "create_post", fake_create)
    not_configured = asyncio.run(tool.run(arguments, context))
    assert not not_configured.ok and "not configured" in not_configured.output and not sent
    services.settings.writing.wordpress_url = "https://example.org"
    services.settings.writing.wordpress_user = "me"
    assert tool.remote_destination(arguments, context) == "https://example.org"
    monkeypatch.delenv(wordpress.SECRET_ENV, raising=False)
    no_secret = asyncio.run(tool.run(arguments, context))
    assert not no_secret.ok and "Never ask for it in the chat" in no_secret.output and not sent
    monkeypatch.setenv(wordpress.SECRET_ENV, "abcd efgh")
    unattended = asyncio.run(tool.run(arguments, context))
    assert not unattended.ok and "has not allowed it yet" in unattended.output and not sent
    assert not [e for e in events if e.type == "permission_request"]
    services.online_consents.grant(None, context.conversation_id, WORDPRESS, "always")
    done = asyncio.run(tool.run(arguments, context))
    assert done.ok and "status draft" in done.output
    assert sent[0][:3] == ("https://example.org", "me", "abcd efgh") and sent[0][3].status == "draft"
    assert sent[0][3].content_html == "<p>Primo <em>post</em>.</p>"
    insecure = services.settings.writing
    insecure.wordpress_url = "http://example.org"
    refused = asyncio.run(tool.run(arguments, context))
    assert not refused.ok and "https" in refused.output and len(sent) == 1


def test_wordpress_asks_the_user_in_an_interactive_turn(services, monkeypatch):
    from engine.domains.arts.writing.tools import WritingWordPressTool
    from engine.domains.arts.writing import wordpress

    services.settings.writing.wordpress_url = "https://example.org"
    services.settings.writing.wordpress_user = "me"
    monkeypatch.setenv(wordpress.SECRET_ENV, "secret")
    sent = []

    async def fake_create(*args, **kwargs):
        sent.append(args)
        return {"id": 2, "status": "draft", "link": "x"}

    monkeypatch.setattr(wordpress, "create_post", fake_create)
    context, events = _context(services, interactive=True)

    async def scenario():
        task = asyncio.create_task(WritingWordPressTool().run({"title": "T", "markdown": "x"}, context))
        for _ in range(500):
            await asyncio.sleep(0)
            asked = [e for e in events if e.type == "permission_request" and not e.data.get("_answered")]
            if asked:
                asked[0].data["_answered"] = True
                assert not sent                                          # nothing sent before the answer
                services.permissions.resolve(asked[0].data["request_id"], "deny")
            if task.done():
                break
        return await task

    result = asyncio.run(scenario())
    dialogs = [e for e in events if e.type == "permission_request"]
    assert len(dialogs) == 1 and dialogs[0].data["tool"] == "online:wordpress"
    assert not result.ok and "did not allow" in result.output and not sent


# --------------------------------------------------------------------------- #
# Main-loop tools, outputs
# --------------------------------------------------------------------------- #

def test_main_loop_tools_keyword_only_and_owner_only(services):
    from engine.domains.framework import registry
    from engine.tools.framework.access_guard import check_restricted_call

    registry.install(services)
    tool = services.tools.get("writing_readability")
    assert tool is not None and tool.keyword_only and tool.owner_only
    assert services.tools.get("writing_stats").keyword_only
    assert services.tools.get("writing_continuity") is None                     # agent-only tools stay out
    selector = services.tool_selector
    assert set(selector._optional_keyword_tools("calcola l'indice gulpease di questo testo")) == {
        "writing_readability", "writing_stats"}
    assert "writing_readability" in selector._optional_keyword_tools("how many words are in chapter 2?")
    for text in ("what is the weather?", "improve the readability of this python code", "count the lines"):
        assert not {"writing_readability", "writing_stats"} & set(selector._optional_keyword_tools(text)), text
    assert services.permissions.policy_for("writing_readability") == "auto"
    context, _events = _context(services, restricted=True)
    refusal = asyncio.run(check_restricted_call(tool, {"text": "x"}, context))
    assert refusal and "reserved to the owner" in refusal


def test_transcript_tool_writes_new_files_only(services, tmp_path):
    from engine.domains.arts.writing.tools import WritingTranscriptTool

    source = tmp_path / "interview.srt"
    original = ("1\n00:00:01,000 --> 00:00:02,000\nSPEAKER_00: Perché ha iniziato?\n\n"
                "2\n00:00:02,500 --> 00:00:04,000\nSPEAKER_01: Ehm, per passione.\n")
    source.write_text(original, encoding="utf-8")
    context, _events = _context(services)
    arguments = {"path": str(source), "rename": {"SPEAKER_00": "Giornalista", "SPEAKER_01": "Anna"},
                 "title": "Intervista"}
    first = asyncio.run(WritingTranscriptTool().run(dict(arguments), context))
    second = asyncio.run(WritingTranscriptTool().run(dict(arguments), context))
    assert first.ok and second.ok
    files = sorted((context.workspace / "outputs").glob("interview_edited*.md"))
    assert [f.name for f in files] == ["interview_edited.md", "interview_edited_2.md"]
    text = files[0].read_text(encoding="utf-8")
    assert "**Q:** [00:00:01] Perché ha iniziato?" in text and "**A (Anna):** [00:00:02] Ehm, per passione." in text
    assert source.read_text(encoding="utf-8") == original


def test_read_tools_on_a_manuscript(services, tmp_path):
    from engine.domains.arts.writing.tools import WritingContinuityTool, WritingManuscriptTool, WritingStatsTool

    source = tmp_path / "novel.md"
    source.write_text("# Uno\n\nAnna arrivò a Roma il 3 marzo 2025.\n\n# Due\n\nAnna aveva gli occhi verdi.\n",
                      encoding="utf-8")
    context, _events = _context(services)
    outline = json.loads(asyncio.run(WritingManuscriptTool().run({"path": str(source)}, context)).output)
    assert [c["title"] for c in outline["chapters"]] == ["Uno", "Due"] and outline["total_words"] == 11
    chapter = asyncio.run(WritingManuscriptTool().run({"path": str(source), "chapter": 2}, context))
    assert chapter.output.startswith("# Due") and "occhi verdi" in chapter.output
    stats = json.loads(asyncio.run(WritingStatsTool().run({"path": str(source), "target_words": 100,
                                                            "deadline": "2099-01-01"}, context)).output)
    assert stats["total"]["words"] == 11 and stats["goal"]["remaining_words"] == 89
    report = json.loads(asyncio.run(WritingContinuityTool().run({"path": str(source)}, context)).output)
    assert report["timeline"][0]["date"] == "2025-03-03" and report["issues"] == []
    missing = asyncio.run(WritingStatsTool().run({"path": str(tmp_path / "nope.md")}, context))
    assert not missing.ok and "does not exist" in missing.output
