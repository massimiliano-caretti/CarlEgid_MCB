"""
The "translation" domain agent in the framework (engine/domains/humanities/translation/agent.py,
engine/domains/humanities/translation/tools.py):

  - the declaration is valid and built in; offered on its Italian / English triggers, its file formats and
    "@translation"; everyday "translate this" sentences and near misses are not offered;
  - ChatRunner, multi-turn: an unrelated turn is byte-identical to agent.domain_agents off; a matching turn offers it
    with the same enum and turn note in every request; the next unrelated turn is back to identical;
  - network users: never offered, never run, the main-loop translation_file refused;
  - translation_file is keyword-only (its words, never a semantic extra) and "auto";
  - a delegated run: its own tools (no delegation), the playbook with its scope, a computed tool result;
  - dependencies: the install command per OS; machine translation and LanguageTool say "not installed";
  - the tools end to end: a model translation is written as a DRAFT (never as final), placeholders checked, the
    source file never changed and outputs never overwritten; XLIFF export / merge; memories (import, lookup,
    pre-translation, TMX export); term bases; QA with terminology; back-translation spot check; CarlEgid's catalogues;
    machine translation (engine mocked) marked draft.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from tests.unit.agents.chat.test_agents_turns import first_request, setup, stable, stable_without_summary, this_turn
from tests.unit.domains.framework.test_framework_on_demand import _enum, _requests, _turn, _whole
from tests.unit.agents.chat.test_workflow_examples import MODEL, call

PO = ('msgid ""\nmsgstr ""\n"Content-Type: text/plain; charset=UTF-8\\n"\n\n'
      'msgid "Hello %s, you have %d messages"\nmsgstr ""\n\nmsgid "Save the file."\nmsgstr ""\n\n'
      'msgid "The printer is off."\nmsgstr ""\n')


@pytest.fixture(autouse=True)
def fresh_dependencies():
    from engine.domains.framework import dependencies
    dependencies.clear_cache()
    yield
    dependencies.clear_cache()


def _agent():
    from engine.domains.framework import registry
    return registry.get("translation")


def _context(services, conversation_id=None, interactive=True, restricted=False, events=None):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        if events is not None:
            events.append(event)

    if conversation_id is None:
        conversation_id = services.conversations.create_conversation(model=MODEL)["id"]
    return ToolContext(conversation_id=conversation_id, model_name=MODEL, services=services, emit=emit,
                       interactive=interactive, restricted=restricted)


def _run(tool, arguments, context):
    return asyncio.run(tool.run(arguments, context))


@pytest.fixture
def isolated_data(services, tmp_path):
    services.settings.translation.data_dir = str(tmp_path / "translation_data")
    return tmp_path


# --------------------------------------------------------------------------- #
# Declaration and offering
# --------------------------------------------------------------------------- #

def test_declaration_valid_and_built_in():
    from engine.domains.framework import registry

    assert "engine.domains.humanities.translation.agent" in registry.BUILTIN_MODULES
    assert list(registry.BUILTIN_MODULES) == sorted(registry.BUILTIN_MODULES)
    agent = _agent()
    assert agent is not None and registry.validate(agent) == [] and agent.owner_only
    tools = {factory().name: factory() for factory in agent.agent_tools + agent.main_tools}
    assert set(agent.auto_tools) == set(tools)
    assert agent.online == () and len(agent.description) < 200 and agent.boundary
    assert len(agent.tools) + len(agent.agent_tools) <= 20                       # context budget
    assert {d.key for d in agent.dependencies} >= {"argostranslate", "opus_mt_models", "languagetool_jar"}


def _decide(text, files=None):
    from engine.domains.framework import registry
    from engine.domains.framework.on_demand import decide

    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]))
    candidates = [c for c in registry.candidates(settings, restricted=False) if c.name == "translation"]

    async def broken(model, texts):
        raise RuntimeError("no embedding model: only the deterministic matches")

    services = SimpleNamespace(settings=SimpleNamespace(memory=SimpleNamespace(embedding_model="emb")),
                               ollama=SimpleNamespace(embed=broken))
    return asyncio.run(decide(services, candidates, text, files=files))


@pytest.mark.parametrize("text", [
    "aggiorna la memoria di traduzione con i file del cliente", "crea un glossario terminologico per il cliente",
    "quante stringhe non tradotte ci sono?", "fai la pretraduzione del manuale",
    "localizzazione dell'app in tedesco", "localizzare il software in francese", "una retrotraduzione di verifica",
    "traduci il documento mantenendo l'impaginazione", "traduci i sottotitoli in inglese",
    "import the TMX into my translation memory", "build a term base from this glossary",
    "app localization for Spain", "post-edit this machine translation", "run a translation QA",
    "translate the report keeping the layout", "translate these subtitles into Italian", "open it in OmegaT",
    "check the XLIFF before sending it back"])
def test_offered_on_triggers(text):
    assert [(o.name, o.reason) for o in _decide(text).offered] == [("translation", "trigger")]


def test_every_plain_trigger_offers_it():
    for trigger in _agent().triggers:
        if trigger.startswith("re:"):
            continue
        decision = _decide(f"una domanda / a question: {trigger} today?")
        assert [o.name for o in decision.offered] == ["translation"], trigger


def test_offered_on_files_and_mention():
    for name in ("client.tmx", "terms.tbx", "manual.xlf", "job.sdlxliff", "job.mqxliff", "it.po", "app.pot",
                 "Localizable.xcstrings", "Localizable.strings", "strings.xml", "messages_it.properties"):
        assert _decide("what is in this file?", files=[name]).offered[0].reason == "file", name
    assert _decide("apri manual_de.xliff").offered[0].reason == "file"
    assert _decide("@translation hello").offered[0].reason == "mention"
    assert _decide("read this", files=["main.ts", "app.json", "config.properties", "data.xml"]).offered == []


@pytest.mark.parametrize("text", [
    "translate this email into English", "traduci questa frase in inglese", "come si dice gatto in francese?",
    "la localizzazione del telefono è attiva", "the robot localization drifts", "my memory is not great",
    "il glossario alla fine del libro", "the cat is on the table", "the strings of my guitar",
    "a parallel parking sensor", "the translation of the Bible by Luther", "i miei file sono spariti",
    "una traduzione letterale va bene", "the lyrics translation of this song"])
def test_near_misses_not_offered(text):
    assert _decide(text).offered == []


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def _with_delegation(services):
    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("search_code", "read_file", "write_file", "delegate_task")]
    return select


def test_unrelated_turns_byte_identical_relevant_turns_offered(services, tmp_path, monkeypatch):
    from engine.domains.framework import registry

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"translation"})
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
    assert "translation" not in _enum(plain)

    for message, reason in (("aggiorna la memoria di traduzione del cliente", "trigger"),
                            ("open client.tmx and check it", "file"),
                            ("@translation translate the manual", "mention")):
        start = len(seen)
        _turn(runner, fake, chat, message,
              scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
        requests = _requests(seen, start)
        assert len(requests) >= 2
        assert all("translation" in _enum(r) for r in requests) and len({r["schemas"] for r in requests}) == 1
        notes = [[m["content"] for m in r["messages"] if "## Agents available" in str(m.get("content"))]
                 for r in requests]
        assert all(n for n in notes) and len({n[-1] for n in notes}) == 1 and message in notes[0][-1]
        assert "- translation: domain agent (Translation & Localisation): translation and localisation" in \
            notes[0][-1]
        run = runner.task_store.runs(chat["id"])[-1]
        decision = next(e for e in runner.task_store.events(run["id"]) if e.get("type") == "on_demand_agents")
        assert decision["offered"][0]["name"] == "translation" and decision["offered"][0]["reason"] == reason

    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    after = first_request(seen, start)
    assert after["schemas"] == off["schemas"]
    assert stable_without_summary(after["messages"][0]["content"], *ids) == stable(off["messages"][0]["content"], *ids)
    assert "Agents available for this request" not in json.dumps(this_turn(after["messages"], unrelated))


def test_network_user_never_gets_the_agent_nor_its_main_tool(services, tmp_path, monkeypatch):
    from engine.domains.framework import registry
    from engine.agents.specialists.specialist_runner import run_specialist
    from engine.tools.framework.access_guard import check_restricted_call

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.tool_selector.select = _with_delegation(services)
    conversation = services.conversations.create_conversation(model=MODEL, user_id="lan-user")
    _turn(runner, fake, conversation, "quante stringhe non tradotte ci sono nella memoria di traduzione di it.po?",
          user_id="lan-user", restricted=True, computer_access=False)
    request = first_request(seen, 0)
    assert "domain agent (Translation" not in json.dumps(request["messages"]) and '"translation"' not in \
        request["schemas"]
    assert "translation_file" not in request["schemas"]
    registry.install(services)
    tool = services.tools.get("translation_file")
    assert tool.keyword_only and tool.owner_only
    network = _context(services, "c", restricted=True)
    assert "reserved to the owner" in asyncio.run(check_restricted_call(tool, {"path": "it.po"}, network))
    report, _ = asyncio.run(run_specialist("translation", "translate it.po", _context(services, restricted=True)))
    assert report.startswith("Unknown agent")


def test_main_loop_tool_keyword_only(services):
    from engine.domains.framework import registry

    registry.install(services)
    selector = services.tool_selector
    assert selector._keyword_only("translation_file")
    for text in ("quante stringhe non tradotte ci sono?", "untranslated strings in the app",
                 "translation progress of de.po", "apri manual.xliff", "how far is Localizable.xcstrings"):
        assert "translation_file" in selector._optional_keyword_tools(text.lower()), text
    for text in ("translate this email", "what is the weather?", "the police report", "go.mod is broken",
                 "a portable speaker"):
        assert "translation_file" not in selector._optional_keyword_tools(text.lower()), text
    for name in ("translation_file", "translation_apply", "translation_qa", "translation_memory"):
        assert services.permissions.policy_for(name) == "auto"


# --------------------------------------------------------------------------- #
# A delegated run
# --------------------------------------------------------------------------- #

def test_delegated_run_tools_playbook_and_computed_result(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    source = tmp_path / "app.po"
    source.write_text(PO, encoding="utf-8")
    services.permissions.set_policy("translation_file", "auto")
    context = _context(services)
    start = len(seen)
    fake.scripts = [call("translation_file", path=str(source), show="untranslated"),
                    {"message": {"content": "Three strings to translate."}, "done": True}]
    report, _ = asyncio.run(run_specialist("translation", "how much is left to translate in app.po?", context))
    assert report == "Three strings to translate."
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    tools = set(first["tools"])
    assert {"translation_file", "translation_apply", "translation_memory", "translation_terms", "translation_qa",
            "translation_mt", "subtitles", "read_file"} <= tools
    assert not tools & {"delegate_task", "delegate_parallel", "find_tools"}
    system = first["messages"][0]["content"]
    assert 'You are CarlEgid\'s "Translation & Localisation" agent' in system
    assert "## Method (Translation & Localisation)" in system and "never present a draft" in system
    assert "Your scope: translation memories, term bases" in system and "Argos Translate" in system
    result = json.dumps(second["messages"], ensure_ascii=False)
    assert '\\"untranslated\\": 3' in result and '\\"source_words\\": 11' in result         # 4 + 3 + 4 words, placeholders not counted


# --------------------------------------------------------------------------- #
# Dependencies
# --------------------------------------------------------------------------- #

def test_missing_messages_per_os():
    from engine.domains.framework import dependencies

    for dep in _agent().dependencies:
        for os_name in ("linux", "windows", "macos"):
            if not dependencies.applies(dep, os_name):
                continue
            text = dependencies.missing_message(dep, os_name)
            command = dependencies.install_command(dep, os_name)
            assert command and f"`{command}`" in text and "Do not install it yourself" in text and dep.licence in text
    deps = {d.key: d for d in _agent().dependencies}
    assert "argospm install translate-en_it" in dependencies.install_command(deps["argostranslate"], "windows")
    assert "%USERPROFILE%" in dependencies.install_command(deps["opus_mt_models"], "windows")
    assert "~/.local/opt/opus-mt/en-it" in dependencies.install_command(deps["opus_mt_models"], "macos")


def test_mt_and_languagetool_say_not_installed(services, isolated_data, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.humanities.translation.tools import TranslationMTTool, TranslationQATool
    from engine.domains.humanities.translation import mt
    from engine.domains.arts.writing import proofing

    monkeypatch.setattr(dependencies, "_engine_module", lambda name: False)
    monkeypatch.setattr(dependencies, "_program", lambda target: "")
    monkeypatch.setattr(dependencies, "_path_exists", lambda *a, **k: False, raising=False)
    monkeypatch.setattr(mt, "_module", lambda name: False)
    monkeypatch.setattr(proofing, "find_languagetool", lambda configured="": [])
    context = _context(services)
    out = _run(TranslationMTTool(), {"texts": ["Hello"], "source_language": "en", "target_language": "it"}, context)
    assert not out.ok and "Argos Translate is not installed" in out.output
    assert "ask the user to install it" in out.output and "translation_apply" in out.output
    status = json.loads(_run(TranslationMTTool(), {"action": "status"}, context).output)
    assert status["argos"]["installed"] is False
    source = isolated_data / "a.po"
    source.write_text(PO.replace('msgid "Save the file."\nmsgstr ""', 'msgid "Save the file."\nmsgstr "Salva."'),
                      encoding="utf-8")
    qa = _run(TranslationQATool(), {"path": str(source), "target_language": "it", "source_language": "en",
                                    "grammar": True}, context)
    first, _, rest = qa.output.partition("\n")              # AR-21: the failed check is never hidden in the payload
    assert qa.ok and first.startswith("PARTIAL: grammar failed (") and "not installed" in first
    assert qa.structured == {"partial": ["grammar"]}
    report = json.loads(rest)
    assert "not installed" in report["grammar"]["error"] and "issues" in report
    plain = _run(TranslationQATool(), {"path": str(source), "target_language": "it", "source_language": "en"}, context)
    assert plain.structured is None and json.loads(plain.output)["issues"] == report["issues"]   # unchanged

    def broken(text, language, command):
        raise ValueError("no answer")

    monkeypatch.setattr(proofing, "find_languagetool", lambda configured="": ["languagetool"])
    monkeypatch.setattr(proofing, "languagetool_check", broken)
    failed = _run(TranslationQATool(), {"path": str(source), "target_language": "it", "source_language": "en",
                                        "grammar": True}, context)
    assert failed.ok and failed.output.startswith("PARTIAL: grammar failed (LanguageTool failed: no answer)\n")
    assert json.loads(failed.output.split("\n", 1)[1])["grammar"] == {"error": "LanguageTool failed: no answer"}


# --------------------------------------------------------------------------- #
# The tools end to end
# --------------------------------------------------------------------------- #

def test_apply_marks_drafts_checks_placeholders_never_overwrites(services, isolated_data):
    from engine.domains.humanities.translation.tools import TranslationApplyTool, TranslationFileTool

    source = isolated_data / "app.po"
    source.write_text(PO, encoding="utf-8")
    before = source.read_bytes()
    context = _context(services)
    tool = TranslationApplyTool()
    arguments = {"path": str(source), "target_language": "it",
                 "translations": {"Hello %s, you have %d messages": "Ciao %s, hai messaggi",
                                  "Save the file.": "Salva il file."}}
    out = _run(tool, arguments, context)
    assert out.ok and out.output.startswith("DRAFT: 2 segment(s)") and "never as final" in out.output
    assert "missing in the target: %d" in out.output and "Fix the placeholder problems" in out.output
    written = out.files[0]
    assert written.parent == context.workspace / "outputs" and written.name == "app_it.po"
    assert written.read_text(encoding="utf-8").count("#, fuzzy") == 2
    again = _run(tool, arguments, context)
    assert again.files[0].name == "app_it_2.po" and source.read_bytes() == before
    stats = json.loads(_run(TranslationFileTool(), {"path": str(written), "show": "drafts"}, context).output)
    assert stats["drafts_to_review"] == 2 and "notice" in stats
    reviewed = _run(tool, {**arguments, "reviewed": True,
                           "translations": {"Save the file.": "Salva il file."}}, context)
    assert "DRAFT" not in reviewed.output and "#, fuzzy" not in reviewed.files[0].read_text(encoding="utf-8")
    assert not _run(tool, {"path": str(source)}, context).ok                      # nothing to write


def test_xliff_export_and_merge_back(services, isolated_data):
    from engine.domains.humanities.translation.tools import TranslationApplyTool

    source = isolated_data / "en.json"
    source.write_text(json.dumps({"title": "Settings", "save": "Save {name}"}), encoding="utf-8")
    context = _context(services)
    tool = TranslationApplyTool()
    exported = _run(tool, {"path": str(source), "export": "xliff", "source_language": "en",
                           "target_language": "de"}, context)
    xlf = exported.files[0]
    assert xlf.suffix == ".xlf" and 'id="save"' in xlf.read_text(encoding="utf-8")
    text = xlf.read_text(encoding="utf-8").replace("<source>Save {name}</source>",
                                                   '<source>Save {name}</source><target state="translated">'
                                                   "{name} speichern</target>")
    xlf.write_text(text, encoding="utf-8")
    merged = _run(tool, {"path": str(source), "from_xliff": str(xlf), "target_language": "de"}, context)
    assert merged.ok and merged.files[0].name == "en_de_DRAFT.json"              # not reviewed by the user
    assert json.loads(merged.files[0].read_text(encoding="utf-8")) == {"save": "{name} speichern"}


def test_memory_tool_import_lookup_pretranslate_export(services, isolated_data):
    from engine.domains.humanities.translation.tools import TranslationMemoryTool

    tool = TranslationMemoryTool()
    context = _context(services)
    old = isolated_data / "old.po"
    old.write_text('msgid "Save the file."\nmsgstr "Salva il file."\n\nmsgid "The printer is on."\n'
                   'msgstr "La stampante è accesa."\n', encoding="utf-8")
    report = json.loads(_run(tool, {"action": "import", "path": str(old), "source_language": "en",
                                    "target_language": "it"}, context).output)
    assert report["added"] == 2
    found = json.loads(_run(tool, {"action": "lookup", "segments": ["The printer is off."], "source_language": "en",
                                   "target_language": "it"}, context).output)
    match = found["matches"]["The printer is off."][0]
    assert match["score"] == 80 and match["target"] == "La stampante è accesa."     # 1 of 5 tokens differs
    new = isolated_data / "new.po"
    new.write_text(PO, encoding="utf-8")
    out = _run(tool, {"action": "pretranslate", "path": str(new), "source_language": "en", "target_language": "it"},
               context)
    assert out.ok and out.output.startswith("DRAFT: 1 fuzzy match(es)")
    text = out.files[0].read_text(encoding="utf-8")
    assert 'msgid "Save the file."\nmsgstr "Salva il file."' in text                # 100%: reviewed
    assert '#, fuzzy\nmsgid "The printer is off."\nmsgstr "La stampante è accesa."' in text
    tmx = _run(tool, {"action": "export", "source_language": "en", "target_language": "it"}, context)
    assert tmx.files[0].suffix == ".tmx" and "<seg>Salva il file.</seg>" in tmx.files[0].read_text(encoding="utf-8")
    listing = json.loads(_run(tool, {"action": "list"}, context).output)
    assert listing["memories"][0]["units"] == 2
    english = isolated_data / "en.txt"
    italian = isolated_data / "it.txt"
    english.write_text("The cat sleeps. The dog barks.", encoding="utf-8")
    italian.write_text("Il gatto dorme. Il cane abbaia.", encoding="utf-8")
    preview = json.loads(_run(tool, {"action": "import", "path": str(english), "target_path": str(italian),
                                     "source_language": "en", "target_language": "it", "preview": True},
                              context).output)
    assert preview["pairs"] == 2 and preview["first"][1] == ["The dog barks.", "Il cane abbaia."]
    assert "Gale-Church" in preview["method"]


def test_terms_and_qa_with_termbase(services, isolated_data):
    from engine.domains.humanities.translation.tools import TranslationQATool, TranslationTermsTool

    context = _context(services)
    terms_tool = TranslationTermsTool()
    glossary = isolated_data / "glossary.csv"
    glossary.write_text("en,it\nprinter,stampante\n", encoding="utf-8")
    assert '"rows": 1' in _run(terms_tool, {"action": "import", "path": str(glossary), "source_language": "en",
                                            "target_language": "it"}, context).output
    assert _run(terms_tool, {"action": "add", "terms": [["printer", "printer", "forbidden"]],
                             "source_language": "en", "target_language": "it"}, context).ok
    found = json.loads(_run(terms_tool, {"action": "lookup", "text": "Two printers", "source_language": "en",
                                         "target_language": "it"}, context).output)
    assert found["terms"][0]["approved"] == ["stampante"] and found["terms"][0]["forbidden"] == ["printer"]
    exported = _run(terms_tool, {"action": "export", "format": "tbx", "source_language": "en",
                                 "target_language": "it"}, context)
    assert "deprecatedTerm-admn-sts" in exported.files[0].read_text(encoding="utf-8")
    translated = isolated_data / "it.po"
    translated.write_text('msgid "The printer has 10 pages."\nmsgstr "La printer ha 100 pagine."\n', encoding="utf-8")
    report = json.loads(_run(TranslationQATool(), {"path": str(translated), "termbase": "main",
                                                   "source_language": "en", "target_language": "it"},
                             context).output)
    assert report["errors"] == 3 and report["counts"] == {"numbers": 1, "terminology": 2}


def test_back_check_and_carlegid_catalogues(services, isolated_data):
    from engine.domains.humanities.translation.tools import TranslationApplyTool, TranslationFileTool, TranslationQATool

    context = _context(services)
    qa_tool = TranslationQATool()
    translated = isolated_data / "it.po"
    translated.write_text('msgid "Turn off the oven."\nmsgstr "Spegni il forno."\n\nmsgid "Use 5 ml."\n'
                          'msgstr "Usa 50 ml."\n', encoding="utf-8")
    sample = json.loads(_run(qa_tool, {"action": "sample", "path": str(translated)}, context).output)
    assert [s["key"] for s in sample["segments"]] == ["Turn off the oven.", "Use 5 ml."]
    report = json.loads(_run(qa_tool, {"action": "back_check", "path": str(translated), "source_language": "en",
                                       "back_translations": {"Turn off the oven.": "Turn off the oven.",
                                                             "Use 5 ml.": "Use 50 ml."}}, context).output)
    assert report["flagged"] == 1 and report["rows"][0]["key"] == "Use 5 ml."
    carlegid = json.loads(_run(qa_tool, {"action": "carlegid", "languages": ["it"]}, context).output)
    assert set(carlegid["languages"]) == {"it"} and carlegid["strings"] > 100
    stats = json.loads(_run(TranslationFileTool(), {"path": "carlegid:de"}, context).output)
    assert stats["units"] == carlegid["strings"] and stats["target_language"] == "de"
    out = _run(TranslationApplyTool(), {"path": "carlegid:de", "translations": {}}, context)
    assert not out.ok
    assert not _run(TranslationFileTool(), {"path": "carlegid:../x"}, context).ok


def test_machine_translation_is_always_a_draft(services, isolated_data, monkeypatch):
    from engine.domains.humanities.translation.tools import TranslationMTTool
    from engine.domains.humanities.translation import mt

    monkeypatch.setattr(mt, "choose", lambda *a, **k: "argos")
    monkeypatch.setattr(mt, "_argos", lambda texts, s, t: [f"[it] {x}" for x in texts])
    source = isolated_data / "app.po"
    source.write_text(PO, encoding="utf-8")
    context = _context(services)
    out = _run(TranslationMTTool(), {"path": str(source), "source_language": "en", "target_language": "it"}, context)
    assert out.ok and out.output.startswith("DRAFT: 3 segment(s) machine-translated with Argos Translate")
    text = out.files[0].read_text(encoding="utf-8")
    assert text.count("#, fuzzy") == 3 and 'msgstr "[it] Hello %s, you have %d messages"' in text
    plain = _run(TranslationMTTool(), {"texts": ["Hello <b>%s</b>"], "source_language": "en",
                                       "target_language": "it"}, context)
    assert plain.output.startswith("DRAFT:") and "[it] Hello <b>%s</b>" in plain.output
    services.settings.translation.mt_engine = "none"
    assert "turned off" in _run(TranslationMTTool(), {"texts": ["x"], "source_language": "en",
                                                      "target_language": "it"}, context).output
