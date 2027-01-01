"""
The social-science "analyst" domain agent (engine/domains/humanities/social_science/agent.py) and its tools, all mocked (no
model, no network, no R / PSPP needed unless a test says it uses the installed PSPP):

  - declaration valid, built in, assembled from the modules; offering on Italian / English triggers, file formats
    (attached and written), "@analyst"; near-miss sentences never offer it; owner only;
  - ChatRunner multi-turn: an unrelated turn byte-identical to agent.domain_agents off, a matching turn offers it with
    the same enum in every request, the next unrelated turn identical again; network users never get it;
  - a delegated run: its tools (module tools in, delegation out), the playbook with "YOU NEVER COMPUTE", a lexicon
    computed by its tool reaching the model;
  - dependencies: install hints per OS, a tool answering "not installed: ask the user" (rainette, FactoMineR, PSPP)
    without running anything;
  - tools: tables read (CSV here, the agent-Python helper on SPSS), corpus built / anonymised into NEW files with a
    private mapping, MCA with an SVG map and classes, the Reinert post-processing on R's JSON, SPSS syntax refused
    (HOST / ERASE) or run with PSPP; a module turned off refuses its tools; a package module installed at run time.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.unit.agents.chat.test_agents_turns import first_request, setup, stable, stable_without_summary
from tests.unit.domains.framework.test_framework_on_demand import _enum, _requests, _turn, _whole, fake_services
from tests.unit.agents.chat.test_workflow_examples import MODEL, call

CORPUS = ("**** *sex_f *age_30\nLa scuola è importante per la famiglia e la scuola aiuta i figli ogni giorno.\n"
          "**** *sex_m *age_40\nIl lavoro è difficile, il lavoro manca e il salario è basso per tutti noi.\n")


def _agent():
    from engine.domains.framework import registry

    return registry.get("analyst")


def _only_analyst(services):
    """The other built-in domain agents stay out of the ChatRunner tests (their similarity is noise here)."""
    from engine.domains.framework import registry

    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"analyst"})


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


def _candidates():
    from engine.domains.framework import registry

    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]))
    return [c for c in registry.candidates(settings, restricted=False) if c.name == "analyst"]


def _run(tool, arguments, context):
    return asyncio.run(tool.run(arguments, context))


# --------------------------------------------------------------------------- #
# Declaration and offering
# --------------------------------------------------------------------------- #

def test_declaration_valid_built_in_and_assembled_from_modules():
    from engine.domains.framework import registry
    from engine.domains.humanities.social_science.modules import all_modules

    agent = _agent()
    assert "engine.domains.humanities.social_science.agent" in registry.BUILTIN_MODULES
    assert list(registry.BUILTIN_MODULES) == sorted(registry.BUILTIN_MODULES)
    assert agent is not None and registry.validate(agent) == [] and agent.owner_only
    names = {factory.name for factory in agent.agent_tools}
    for module in all_modules():
        assert {factory.name for factory in module.tools} <= names, module.key
        assert set(module.triggers) <= set(agent.triggers) and set(module.files) <= set(agent.files)
        assert module.playbook.strip() in agent.playbook
    assert {"social_modules", "social_read_data", "social_reinert", "social_factor_analysis", "social_spss",
            "social_run_r"} <= names
    assert len(agent.agent_tools) + len(agent.tools) <= registry.MAX_AGENT_TOOLS
    assert all(factory().read_only for factory in agent.agent_tools if factory.name in agent.auto_tools)
    assert not {"social_run_r", "social_spss", "social_corpus", "social_export"} & set(agent.auto_tools)
    assert len({dep.key for dep in agent.dependencies}) == len(agent.dependencies)


@pytest.mark.parametrize("message", [
    "fai una classificazione Reinert del corpus come in IRaMuTeQ", "analizza le interviste con il metodo Reinert",
    "fammi un'analisi delle corrispondenze multiple con i valori-test", "run a multiple correspondence analysis",
    "scrivi la sintassi SPSS per un chi quadrato", "compute Cronbach's alpha for the scale", "apri il progetto NVivo",
    "analizza le risposte del questionario", "fit a structural equation model with lavaan",
    "convert my Gephi network", "analisi testuale delle domande aperte", "the open-ended questions of our survey",
    "@analyst help me with my thesis data",
])
def test_triggers_offer_the_agent(message):
    from engine.domains.framework.on_demand import decide

    decision = asyncio.run(decide(fake_services(), _candidates(), message, files=[]))
    assert decision.names == ["analyst"], message
    assert decision.offered[0].reason in ("trigger", "mention"), message


@pytest.mark.parametrize("message", [
    "write a python function that computes the mean of a list", "fix the failing test in the parser",
    "translate this paragraph into French", "the regression test suite is slow", "rinomina le variabili nel codice",
    "plot the training loss of the network", "aggiorna il file di configurazione", "send the report to Marco",
    "what time is the train to Pisa?", "group these files by date",
])
def test_near_misses_do_not_offer_it(message):
    from engine.domains.framework.on_demand import decide

    vectors = {}

    async def embed(model, texts):                       # orthogonal vectors: no similarity offer
        return [vectors.setdefault(t, [1.0 if i == len(vectors) % 8 else 0.0 for i in range(8)]) for t in texts]

    services = SimpleNamespace(settings=SimpleNamespace(memory=SimpleNamespace(embedding_model="emb")),
                               ollama=SimpleNamespace(embed=embed))
    assert asyncio.run(decide(services, _candidates(), message, files=[])).names == [], message


def test_file_formats_mention_and_switches():
    from engine.domains.framework import registry
    from engine.domains.framework.on_demand import decide

    for message, files in (("describe it", ["survey.sav"]), ("run analysis.sps please", []),
                           ("look at project.qdpx", []), ("read interview03.eaf", []), ("open rete.gexf", []),
                           ("summarise results.omv", []), ("check out.spv", [])):
        decision = asyncio.run(decide(fake_services(), _candidates(), message, files=files))
        assert decision.names == ["analyst"] and decision.offered[0].reason == "file", message
    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=["analyst"]))
    assert "analyst" not in [c.name for c in registry.candidates(settings, restricted=False)]
    settings.agent.domain_agents_disabled = []
    assert "analyst" not in [c.name for c in registry.candidates(settings, restricted=True)]     # owner only


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def test_unrelated_turns_byte_identical_analyst_turns_offered(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_analyst(services)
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
    assert "analyst" not in _enum(plain)

    for message in ("fai una classificazione Reinert del corpus", "run Cronbach's alpha with SPSS syntax",
                    "@analyst describe my questionnaire data"):
        start = len(seen)
        _turn(runner, fake, chat, message,
              scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
        requests = _requests(seen, start)
        assert len(requests) >= 2
        assert all("analyst" in _enum(r) for r in requests) and len({r["schemas"] for r in requests}) == 1
        everything = json.dumps(requests[0]["messages"], ensure_ascii=False)
        assert "- analyst: domain agent (Social-science analyst): social-science analyst" in everything
        assert "- analyst: domain agent (Social-science analyst)" in json.dumps(requests[-1]["messages"],
                                                                              ensure_ascii=False)

    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    after = first_request(seen, start)
    assert after["schemas"] == off["schemas"]
    assert stable_without_summary(after["messages"][0]["content"], *ids) == stable(off["messages"][0]["content"], *ids)


def test_network_user_never_gets_it(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_analyst(services)
    services.tool_selector.select = _with_delegation(services)
    conversation = services.conversations.create_conversation(model=MODEL, user_id="lan-user")
    _turn(runner, fake, conversation, "fai una classificazione Reinert del corpus", user_id="lan-user",
          restricted=True, computer_access=False)
    request = first_request(seen, 0)
    assert "- analyst: domain agent" not in json.dumps(request["messages"]) and '"analyst"' not in request["schemas"]
    context, _events = _context(services, restricted=True)
    report, _ = asyncio.run(run_specialist("analyst", "x", context))
    assert report.startswith("Unknown agent")


# --------------------------------------------------------------------------- #
# A delegated run
# --------------------------------------------------------------------------- #

def test_delegated_run_tools_playbook_and_computed_result(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.permissions.set_policy("social_text_analysis", "auto")
    context, _events = _context(services)
    start = len(seen)
    fake.scripts = [call("social_text_analysis", action="lexicon", text=CORPUS),
                    {"message": {"content": "30 occurrences."}, "done": True}]
    report, _ = asyncio.run(run_specialist("analyst", "lessico del corpus", context))
    assert report == "30 occurrences."
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    tools = set(first["tools"])
    assert {"social_text_analysis", "social_reinert", "social_factor_analysis", "social_spss", "read_file"} <= tools
    assert not tools & {"delegate_task", "delegate_parallel", "find_tools", "arena", "team_task"}
    system = first["messages"][0]["content"]
    assert 'You are CarlEgid\'s "Social-science analyst" agent' in system
    assert "## Method (Social-science analyst)" in system and "YOU NEVER COMPUTE" in system
    assert "### Module IRaMuTeQ (text analysis)" in system and "### Module SPSS / PSPP" in system
    assert "## Tools on this computer" in system
    result = json.dumps(second["messages"], ensure_ascii=False)
    assert '\\"occurrences\\": 30' in result  # 15 + 15 word forms, counted by hand


# --------------------------------------------------------------------------- #
# Dependencies
# --------------------------------------------------------------------------- #

def test_every_dependency_has_an_install_hint_per_os():
    from engine.domains.framework import dependencies

    for dep in _agent().dependencies:
        for os_name in dep.oses or ("linux", "windows", "macos"):
            text = dependencies.missing_message(dep, os_name)
            assert "is not installed: ask the user" in text and "Do not install it yourself" in text
            assert dependencies.install_command(dep, os_name) or dep.url
            assert dep.licence
    by_key = {dep.key: dep for dep in _agent().dependencies}
    assert "install.packages('rainette'" in dependencies.install_command(by_key["r_rainette"], "windows")
    assert dependencies.install_command(by_key["rscript"], "windows") == "winget install RProject.R"
    assert dependencies.install_command(by_key["pspp"], "linux") == "sudo apt install pspp"


def _no_r(monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.humanities.social_science import runner

    dependencies.clear_cache()
    monkeypatch.setattr(dependencies, "_r_packages", lambda names: frozenset())

    async def never(*args, **kwargs):
        raise AssertionError("no program may run when a dependency is missing")

    monkeypatch.setattr(runner, "run_program", never)


def test_reinert_and_factominer_say_what_is_missing(services, tmp_path, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.humanities.social_science.tools import SocialFactorAnalysisTool, SocialReinertTool

    _no_r(monkeypatch)
    corpus = tmp_path / "corpus.txt"
    corpus.write_text(CORPUS, encoding="utf-8")
    context, _events = _context(services)
    try:
        result = _run(SocialReinertTool(), {"path": str(corpus)}, context)
        assert not result.ok and "R package rainette is not installed: ask the user" in result.output
        assert "install.packages('rainette'" in result.output
        data = tmp_path / "s.csv"
        data.write_text("a;b\nx;y\nx;z\ny;z\n", encoding="utf-8")
        result = _run(SocialFactorAnalysisTool(), {"path": str(data), "method": "mca", "active": ["a", "b"],
                                                   "engine": "r"}, context)
        assert not result.ok and "R package FactoMineR is not installed" in result.output
    finally:
        dependencies.clear_cache()
    assert corpus.read_text(encoding="utf-8") == CORPUS


def test_spss_run_refuses_host_and_reports_missing_pspp(services, tmp_path, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.humanities.social_science.tools import SocialSpssTool

    _no_r(monkeypatch)
    monkeypatch.setattr(dependencies, "_program", lambda target: "")
    monkeypatch.setattr(dependencies, "_agent_env_program", lambda python, target: "")
    data = tmp_path / "d.csv"
    data.write_text("sex;score\n1;10\n2;12\n1;9\n", encoding="utf-8")
    context, _events = _context(services)
    try:
        refused = _run(SocialSpssTool(), {"action": "run", "data": str(data),
                                          "syntax": "FREQUENCIES sex.\nHOST COMMAND=['rm -rf ~']."}, context)
        assert not refused.ok and "Refused: the syntax contains HOST" in refused.output
        missing = _run(SocialSpssTool(), {"action": "run", "data": str(data),
                                          "steps": [{"procedure": "frequencies", "variables": ["sex"]}]}, context)
        assert not missing.ok and "GNU PSPP is not installed: ask the user" in missing.output
        assert "runs in SPSS as it is" in missing.output
        written = _run(SocialSpssTool(), {"action": "syntax", "data": str(data),
                                          "steps": [{"procedure": "descriptives", "variables": ["score"]}]}, context)
        assert written.ok and "DESCRIPTIVES /VARIABLES=score" in written.output and "sex F8.0" in written.output
    finally:
        dependencies.clear_cache()
    outputs = sorted(p.name for p in (context.workspace / "outputs").glob("*.sps"))
    assert outputs == ["d_syntax.sps", "d_syntax_2.sps", "d_syntax_3.sps"]           # never overwritten


def test_pspp_messages_wrapped_differently_count_once():
    """The console and the .txt output wrap the same message at different widths (the width depends on the length
    of the file path): it is one error, with its whole text, not two."""
    from engine.domains.humanities.social_science.spss import parse_messages

    console = "/tmp/pytest-99/d_syntax.sps:12.1-12.11: error: NONPAR CORR: NONPAR CORR is not yet implemented.\n"
    text = ("/tmp/pytest-100/d_syntax.sps:12.1-12.11: error: NONPAR CORR: NONPAR CORR is not yet\nimplemented.\n"
            "/tmp/pytest-100/d_syntax.sps:14.1-14.4: error: FOO: unknown command.\n")
    messages = parse_messages(console + "\n" + text)
    assert [(m["line"], m["level"]) for m in messages] == [(12, "error"), (14, "error")]
    assert messages[0]["text"] == "NONPAR CORR: NONPAR CORR is not yet implemented."
    assert len(parse_messages(text + console)) == 2 and parse_messages(text + console)[0]["text"].endswith("implemented.")


@pytest.mark.skipif(not shutil.which("pspp"), reason="GNU PSPP not installed")
def test_spss_run_with_pspp(services, tmp_path, monkeypatch):
    """The real PSPP (outside the sandbox: run_program replaced by a plain subprocess)."""
    from engine.domains.humanities.social_science import runner
    from engine.domains.humanities.social_science.tools import SocialSpssTool

    async def plain(context, argv, *, readable, label, timeout_s=None, cwd=None):
        done = subprocess.run(argv, capture_output=True, text=True, timeout=120, cwd=cwd)
        return runner.ProgramRun(done.returncode, done.stdout + done.stderr)

    monkeypatch.setattr(runner, "run_program", plain)
    data = tmp_path / "d.csv"
    data.write_text("sex;score\n1;10\n2;12\n1;9\n2;15\n1;11\n2;14\n", encoding="utf-8")
    context, _events = _context(services)
    result = _run(SocialSpssTool(), {"action": "run", "data": str(data), "steps": [
        {"procedure": "t-test", "group": "sex", "levels": [1, 2], "variables": ["score"]},
        {"procedure": "correlations", "method": "spearman", "variables": ["sex", "score"]}]}, context)
    assert result.ok, result.output
    assert "Independent Samples Test" in result.output or "Independent Samples" in result.output
    # Spearman (NONPAR CORR) depends on the PSPP version installed: 2.0 answers "not yet implemented" and the tool
    # points the agent to R; a PSPP that implements it prints the correlations without errors
    if "not yet implemented" in result.output:
        assert "1 error(s)" in result.output and "compute it in R" in result.output
    else:
        assert "0 error(s)" in result.output and "spearman" in result.output.lower()


# --------------------------------------------------------------------------- #
# Tools
# --------------------------------------------------------------------------- #

def test_read_data_and_describe_groups_on_csv(services, tmp_path):
    from engine.domains.humanities.social_science.tools import SocialDescribeGroupsTool, SocialReadDataTool

    data = tmp_path / "survey.csv"
    rows = ["group;likes;age"] + [f"A;yes;{20 + i}" for i in range(12)] + [f"B;no;{40 + i}" for i in range(12)] \
        + ["B;yes;50", "A;;30"]
    data.write_text("\n".join(rows) + "\n", encoding="utf-8")
    context, _events = _context(services)
    read = json.loads(_run(SocialReadDataTool(), {"path": str(data)}, context).output)
    variables = {v["name"]: v for v in read["variables"]}
    assert read["rows_read"] == 26 and variables["likes"]["missing"] == 1
    assert variables["likes"]["frequencies"][0] == {"value": "yes", "label": "", "n": 13, "percent": 52.0}
    ages = [20 + i for i in range(12)] + [40 + i for i in range(12)] + [50, 30]
    assert variables["age"]["mean"] == pytest.approx(round(sum(ages) / len(ages), 4))
    described = json.loads(_run(SocialDescribeGroupsTool(), {"path": str(data), "group": "group",
                                                             "categorical": ["likes"], "numeric": ["age"]},
                                context).output)
    over_a = described["classes"]["A"]["over"][0]
    assert over_a["category"] == "likes=yes" and over_a["v_test"] > 3
    assert described["classes"]["B"]["numeric"][0]["variable"] == "age"


def test_corpus_tool_writes_new_files_and_private_mapping(services, tmp_path):
    from engine.domains.humanities.social_science.tools import SocialCorpusTool, SocialTextAnalysisTool

    transcript = tmp_path / "intervista.txt"
    original = "Marco: Come si chiama?\nAnna: Anna Rossi, abito a Bologna.\nMarco: Grazie Anna.\n"
    transcript.write_text(original, encoding="utf-8")
    context, _events = _context(services)
    built = _run(SocialCorpusTool(), {"action": "from_transcript", "path": str(transcript), "per": "turn"}, context)
    assert built.ok and json.loads(built.output)["texts"] == 3
    corpus_file = Path(json.loads(built.output)["written"])
    assert corpus_file.name == "intervista_corpus.txt" and corpus_file.parent == context.workspace / "outputs"
    first = _run(SocialCorpusTool(), {"action": "anonymise", "path": str(corpus_file),
                                      "names": ["Anna Rossi", "Anna", "Marco"]}, context)
    second = _run(SocialCorpusTool(), {"action": "anonymise", "path": str(corpus_file), "names": ["Anna"]}, context)
    assert first.ok and second.ok
    outputs = context.workspace / "outputs"
    assert sorted(p.name for p in outputs.glob("intervista_corpus_anonymised*.txt")) == [
        "intervista_corpus_anonymised.txt", "intervista_corpus_anonymised_2.txt"]
    anonymised = (outputs / "intervista_corpus_anonymised.txt").read_text(encoding="utf-8")
    assert "Anna" not in anonymised and "Marco" not in anonymised and "*speaker_Person" in anonymised
    mapping_file = outputs / "intervista_corpus_pseudonyms_PRIVATE.json"
    assert json.loads(mapping_file.read_text(encoding="utf-8"))["Person01"] == "Anna Rossi"
    if os.name == "posix":
        assert stat.S_IMODE(mapping_file.stat().st_mode) == 0o600
    assert transcript.read_text(encoding="utf-8") == original
    check = json.loads(_run(SocialTextAnalysisTool(), {"action": "check", "path": str(corpus_file)}, context).output)
    assert check["valid"] and check["variables"]["speaker"] == {"Marco": 2, "Anna": 1}
    bad = _run(SocialTextAnalysisTool(), {"action": "lexicon", "text": "no header"}, context)
    assert not bad.ok and "not an IRaMuTeQ corpus" in bad.output


def test_factor_analysis_mca_with_classes_and_map(services, tmp_path):
    from engine.domains.humanities.social_science.tools import SocialFactorAnalysisTool

    lines = ["likes;car;area;group"]
    for i in range(40):
        a = i < 20
        lines.append(f"{'yes' if (a and i % 7) or (not a and i % 7 == 0) else 'no'};"
                     f"{'car' if (a and i % 5) or (not a and i % 5 == 0) else 'bus'};{['n', 'c', 's'][i % 3]};"
                     f"{'A' if a else 'B'}")
    data = tmp_path / "s.csv"
    data.write_text("\n".join(lines) + "\n", encoding="utf-8")
    context, _events = _context(services)
    result = _run(SocialFactorAnalysisTool(), {"path": str(data), "method": "mca", "active": ["likes", "car", "area"],
                                               "supplementary": ["group"], "classify": True, "k": 2}, context)
    assert result.ok, result.output
    payload = json.loads(result.output)
    eig = payload["numpy"]["eigenvalues"]
    assert sum(e["eigenvalue"] for e in eig) == pytest.approx((7 - 3) / 3, abs=1e-3)
    assert payload["classes"]["k"] == 2 and sum(payload["classes"]["sizes"].values()) == 40
    assert payload["classes"]["description"]["links"]
    names = sorted(p.name for p in result.files)
    assert names == ["s_classes.csv", "s_mca_map.svg"]
    assert (context.workspace / "outputs" / "s_mca_map.svg").read_text(encoding="utf-8").startswith("<svg")
    ca = _run(SocialFactorAnalysisTool(), {"path": str(data), "method": "ca", "rows": "area", "columns": "likes"},
              context)
    assert ca.ok and json.loads(ca.output)["table"]["rows"] == ["c", "n", "s"]


def test_reinert_post_processing_of_r_results(services, tmp_path, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.humanities.social_science import rengine
    from engine.domains.humanities.social_science.tools import SocialReinertTool

    corpus = tmp_path / "c.txt"
    corpus.write_text(CORPUS, encoding="utf-8")
    monkeypatch.setattr(dependencies, "require", lambda agent, keys, settings=None: "")
    captured = {}

    async def fake_run_fixed(context, script, parameters, folder, stem, readable, label):
        captured.update(parameters)
        path = folder / f"{stem}.R"
        folder.mkdir(parents=True, exist_ok=True)
        path.write_text(script, encoding="utf-8")
        return ({"rainette_version": "0.3.1", "quanteda_version": "4.0", "segments": 4, "features": 6, "k": 2,
                 "groups": [1, 1, 2, None],
                 "segment_text": ["la scuola aiuta", "scuola famiglia", "il lavoro manca", "altro"],
                 "docvars": {"sex": ["f", "f", "m", "m"], "segment_source": ["a", "b", "c", "d"]},
                 "terms": [[{"feature": "scuola", "chi2": 5.2, "p": 0.02, "n_target": 2}],
                           [{"feature": "lavoro", "chi2": 4.1, "p": 0.04, "n_target": 1}]],
                 "double": {"groups": [1, 1, None, None], "assigned": 2}}, path)

    monkeypatch.setattr(rengine, "run_fixed", fake_run_fixed)
    context, _events = _context(services)
    result = _run(SocialReinertTool(), {"path": str(corpus), "k": 2}, context)
    assert result.ok, result.output
    payload = json.loads(result.output)
    assert captured["seed"] == services.settings.socialscience.seed and captured["double"] is True
    assert payload["class_sizes"] == {"1": {"segments": 2, "percent": 50.0}, "2": {"segments": 1, "percent": 25.0}}
    assert payload["terms"]["1"][0] == {"term": "scuola", "chi2": 5.2, "p": 0.02, "in_class": 2}
    assert payload["typical_segments"]["1"][0]["segment"] in ("la scuola aiuta", "scuola famiglia")
    assert payload["stability"]["double_vs_simple"] == {"1": {"segments": 2, "main_simple_class": "1",
                                                              "share_in_it": 100.0}}
    assert payload["variable_links"][0]["variable"] == "sex"           # segment_source is per segment: left out
    assert payload["software"] == "R rainette 0.3.1 / quanteda 4.0" and payload["terms_kept"] == 6
    assert any(p.suffix == ".svg" for p in result.files)


def test_module_turned_off_refuses_its_tools(services, tmp_path):
    from engine.domains.humanities.social_science.tools import SocialModulesTool, SocialReadDataTool, SocialTextAnalysisTool

    context, _events = _context(services)
    services.settings.socialscience.modules_disabled = ["iramuteq"]
    refused = _run(SocialTextAnalysisTool(), {"action": "check", "text": CORPUS}, context)
    assert not refused.ok and "module of the social-science agent is turned off" in refused.output
    data = tmp_path / "a.csv"
    data.write_text("x\n1\n", encoding="utf-8")
    assert _run(SocialReadDataTool(), {"path": str(data)}, context).ok              # core tools keep working
    listing = json.loads(_run(SocialModulesTool(), {}, context).output)
    states = {m["key"]: m["enabled"] for m in listing["modules"]}
    assert states["iramuteq"] is False and states["spad"] is True
    services.settings.socialscience.modules_disabled = []
    assert _run(SocialTextAnalysisTool(), {"action": "check", "text": CORPUS}, context).ok


def test_package_module_installed_at_run_time():
    from engine.domains.framework import registry
    from engine.domains.humanities.social_science import agent as analyst
    from engine.domains.humanities.social_science import modules
    from engine.tools.framework.base import Tool, ToolResult

    class ExtraTool(Tool):
        name = "social_extra_demo"
        description = "demo"
        read_only = True

        async def run(self, arguments, context):
            return ToolResult("ok")

    module = modules.SocialModule("demo", "Demo", "a demo module", {"DemoApp": "partial: demo"}, tools=(ExtraTool,),
                                  triggers=("demoapp analysis",), files=(".demo",), playbook="### Module demo\nx")
    try:
        agent = analyst.install_module(module)
        assert registry.get("analyst") is agent
        assert "social_extra_demo" in {f.name for f in agent.agent_tools} and "demoapp analysis" in agent.triggers
        assert ".demo" in agent.files and "### Module demo" in agent.playbook
        assert "social_extra_demo" in agent.auto_tools
    finally:
        modules.unregister_module("demo")
        analyst.AGENT = registry.register(analyst.build_agent())
    assert "social_extra_demo" not in {f.name for f in registry.get("analyst").agent_tools}


def _agent_python() -> str | None:
    """A Python with pandas + pyreadstat for the helper test (the agent's environment on this machine, if any)."""
    candidates = [os.environ.get("CARLEGID_AGENT_PYTHON"), sys.executable,
                  str(Path.home() / "miniforge3" / "envs" / "chatbot_agent" / "bin" / "python")]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            probe = subprocess.run([candidate, "-c", "import pandas, pyreadstat"], capture_output=True)
            if probe.returncode == 0:
                return candidate
    return None


@pytest.mark.skipif(_agent_python() is None, reason="no Python with pandas + pyreadstat")
def test_helper_writes_and_reads_spss_with_labels(tmp_path):
    from engine.domains.humanities.social_science.data import HELPER, MARKER

    python = _agent_python()
    target = tmp_path / "s.sav"
    request = tmp_path / "r.json"
    request.write_text(json.dumps({"path": str(target), "format": "sav",
                                   "columns": {"sex": [1, 2, 1], "score": [10.5, 12.0, None]},
                                   "variables": [{"name": "sex", "label": "Sex",
                                                  "value_labels": {"1": "female", "2": "male"}}]}), encoding="utf-8")

    def helper(*arguments):
        done = subprocess.run([python, "-I", str(HELPER), *arguments], capture_output=True, text=True, timeout=120)
        line = next(line for line in done.stdout.splitlines() if line.startswith(MARKER))
        return json.loads(line[len(MARKER):])

    assert helper("write", str(request))["ok"]
    read = helper("read", str(target), "0", "1")
    assert read["ok"] and read["columns"]["sex"] == ["female", "male", "female"]
    assert read["columns"]["score"][2] is None
    variables = {v["name"]: v for v in read["variables"]}
    assert variables["sex"]["label"] == "Sex"
