"""
The "academic" domain agent in the framework (engine/domains/science/academic/agent.py, engine/domains/science/academic/tools.py):

  - the declaration is valid and built in; offered on its Italian / English triggers, its file formats and
    "@academic"; near-miss sentences with everyday words (paper, review, abstract, thesis...) are not offered;
  - ChatRunner, multi-turn: an unrelated turn is byte-identical to agent.domain_agents off; a matching turn offers it
    with the same enum and turn note in every request; the next unrelated turn is back to identical;
  - network users: never offered, never run, the main-loop academic_doi refused;
  - academic_doi is keyword-only (a DOI / BibTeX request, never a semantic extra) and "auto"; academic_build asks;
  - a delegated run: its own tools, delegation only to the writing agent, the playbook and its scope, a computed
    tool result;
  - dependencies: the install command per OS; TeX, matplotlib, chktex and a venue class say "not installed"
    (nothing is installed);
  - online: the scholarly services are declared (status line) before any contact, no dialog (public reads); a fake
    reference is NOT FOUND end to end;
  - the tools end to end on a CEUR-ART sample: references cleaned into a NEW file (never overwritten), Zotero read
    from zotero.sqlite when the local API does not answer, LaTeX and venue checks, the review matrix rejecting
    invented quotes, the claim check, the response letter, deadlines, a build refused on unsafe TeX.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from tests.support.samples import academic_samples as samples
from tests.unit.agents.chat.test_agents_turns import first_request, setup, stable, stable_without_summary, this_turn
from tests.unit.domains.framework.test_framework_on_demand import _enum, _requests, _turn, _whole
from tests.unit.agents.chat.test_workflow_examples import MODEL, call


@pytest.fixture(autouse=True)
def fresh_dependencies():
    from engine.domains.framework import dependencies
    dependencies.clear_cache()
    yield
    dependencies.clear_cache()


def _agent():
    from engine.domains.framework import registry
    return registry.get("academic")


def _context(services, conversation_id=None, interactive=True, restricted=False, events=None, project_root=None):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        if events is not None:
            events.append(event)

    if conversation_id is None:
        conversation_id = services.conversations.create_conversation(model=MODEL)["id"]
    return ToolContext(conversation_id=conversation_id, model_name=MODEL, services=services, emit=emit,
                       interactive=interactive, restricted=restricted, project_root=project_root)


def _run(tool, arguments, context):
    return asyncio.run(tool.run(arguments, context))


def _transport(monkeypatch, handler):
    from engine.integrations.science_databases import client

    monkeypatch.setattr(client, "TRANSPORT", httpx.MockTransport(handler))
    client.LIMITER.reset()


# --------------------------------------------------------------------------- #
# Declaration and offering
# --------------------------------------------------------------------------- #

def test_declaration_valid_and_built_in():
    from engine.domains.framework import registry

    assert "engine.domains.science.academic.agent" in registry.BUILTIN_MODULES
    assert list(registry.BUILTIN_MODULES) == sorted(registry.BUILTIN_MODULES)
    agent = _agent()
    assert agent is not None and registry.validate(agent) == [] and agent.owner_only
    tools = {factory().name: factory() for factory in agent.agent_tools + agent.main_tools}
    assert set(agent.auto_tools) == set(tools) - {"academic_build"}
    assert all(not tools[name].always_confirm({}, None) for name in agent.auto_tools)
    assert all(not s.consent for s in agent.online) and agent.can_call == ("writing",)
    assert agent.boundary and "writing" in agent.boundary
    assert len(agent.tools) + len(agent.agent_tools) <= 22                       # context budget
    readers = [t for t in tools.values() if t.path_scope == "file_read"]
    assert readers and all(t.reads_external_files for t in readers)


def _decide(text, files=None):
    from engine.domains.framework import registry
    from engine.domains.framework.on_demand import decide

    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]))
    candidates = [c for c in registry.candidates(settings, restricted=False) if c.name == "academic"]

    async def broken(model, texts):
        raise RuntimeError("no embedding model: only the deterministic matches")

    services = SimpleNamespace(settings=SimpleNamespace(memory=SimpleNamespace(embedding_model="emb")),
                               ollama=SimpleNamespace(embed=broken))
    return asyncio.run(decide(services, candidates, text, files=files))


@pytest.mark.parametrize("text", [
    "fammi una revisione della letteratura sui transformer", "pulisci il mio file BibTeX",
    "verifica i DOI della bibliografia", "prepara la risposta ai revisori", "controlla il template CEUR-WS",
    "esporta da Zotero la collezione della tesi", "ci sono articoli ritrattati tra le citazioni?",
    "quando scade la call for papers?", "draft the rebuttal for the reviewers", "search arXiv for sheaf networks",
    "is the camera-ready version within the page limit?", "fix the overfull hbox warnings",
    "check my LNCS paper", "find the citation counts on Semantic Scholar", "tesi di dottorato in informatica",
    "do forward snowballing from this paper"])
def test_offered_on_triggers(text):
    assert [(o.name, o.reason) for o in _decide(text).offered] == [("academic", "trigger")]


def test_every_declared_trigger_offers_it():
    for trigger in _agent().triggers:
        if trigger.startswith("re:"):
            continue
        decision = _decide(f"una domanda / a question: {trigger} today?")
        assert [o.name for o in decision.offered] == ["academic"], trigger
    for text in ("the camera ready version is due", "a PRISMA flow diagram", "verify these DOIs", "an LNCS paper"):
        assert [o.name for o in _decide(text).offered] == ["academic"], text


def test_offered_on_files_and_mention():
    assert _decide("what is in this file?", files=["references.bib"]).offered[0].reason == "file"
    assert _decide("clean library.ris please").offered[0].reason == "file"
    assert _decide("open it", files=["main.tex"]).offered[0].reason == "file"
    assert _decide("@academic hello").offered[0].reason == "mention"


@pytest.mark.parametrize("text", [
    "the camera is ready to record", "ho letto un articolo interessante sul giornale", "write an abstract class",
    "the review of the restaurant was bad", "a paper bag for the groceries", "il revisore dei conti ha firmato",
    "my thesis is that the economy will recover", "cita la fonte di questa notizia", "the doi of the sea",
    "send the paper to the printer", "the lnc is a gene", "il convegno di ieri era noioso",
    "mi serve una citazione famosa di Einstein", "rate my essay"])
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
    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"academic"})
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
    assert "academic" not in _enum(plain)

    for message, reason in (("verifica le voci del mio file BibTeX su Crossref", "trigger"),
                            ("clean refs.bib and merge the duplicates", "file"),
                            ("@academic find papers on sheaf neural networks", "mention")):
        start = len(seen)
        _turn(runner, fake, chat, message,
              scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
        requests = _requests(seen, start)
        assert len(requests) >= 2
        assert all("academic" in _enum(r) for r in requests) and len({r["schemas"] for r in requests}) == 1
        notes = [[m["content"] for m in r["messages"] if "## Agents available" in str(m.get("content"))]
                 for r in requests]
        assert all(n for n in notes) and len({n[-1] for n in notes}) == 1 and message in notes[0][-1]
        assert "- academic: domain agent (Academic Research & Publishing): academic research" in notes[0][-1]
        run = runner.task_store.runs(chat["id"])[-1]
        decision = next(e for e in runner.task_store.events(run["id"]) if e.get("type") == "on_demand_agents")
        assert decision["offered"][0]["name"] == "academic" and decision["offered"][0]["reason"] == reason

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
    _turn(runner, fake, conversation, "verifica la bibliografia BibTeX e la DOI 10.1000/xyz123 per la citazione",
          user_id="lan-user", restricted=True, computer_access=False)
    request = first_request(seen, 0)
    assert "domain agent (Academic" not in json.dumps(request["messages"]) and '"academic"' not in request["schemas"]
    assert "academic_doi" not in request["schemas"]
    registry.install(services)
    tool = services.tools.get("academic_doi")
    assert tool.keyword_only and tool.owner_only
    network = _context(services, "c", restricted=True)
    assert "reserved to the owner" in asyncio.run(check_restricted_call(tool, {}, network))
    report, _ = asyncio.run(run_specialist("academic", "find papers", _context(services, restricted=True)))
    assert report.startswith("Unknown agent")


def test_main_loop_tool_keyword_only(services):
    from engine.domains.framework import registry

    registry.install(services)
    selector = services.tool_selector
    assert selector._keyword_only("academic_doi")
    for text in ("dammi il bibtex del doi 10.1000/xyz123", "bibtex for arxiv 1706.03762",
                 "is the doi 10.1038/nature14539 retracted?", "la citazione del doi 10.1000/abc"):
        assert "academic_doi" in selector._optional_keyword_tools(text.lower()), text
    for text in ("what is the weather?", "write a bibliography", "the paper is on the table", "doing well"):
        assert "academic_doi" not in selector._optional_keyword_tools(text.lower())
    assert services.permissions.policy_for("academic_doi") == "auto"
    assert services.permissions.policy_for("academic_search") == "auto"
    assert services.permissions.policy_for("academic_build") != "auto"


# --------------------------------------------------------------------------- #
# A delegated run
# --------------------------------------------------------------------------- #

def test_delegated_run_tools_playbook_and_computed_result(services, tmp_path, monkeypatch):
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    context = _context(services)
    start = len(seen)
    arguments = {"action": "deadlines", "name": "ECAI",                         # "name" is also call()'s own
                 "items": [{"label": "paper", "date": "2026-11-15", "time": "23:59", "zone": "AoE"}]}
    fake.scripts = [{"message": {"content": "", "tool_calls": [{"function": {"name": "academic_venue",
                                                                             "arguments": arguments}}]}, "done": True},
                    {"message": {"content": "Deadline converted."}, "done": True}]
    report, _ = asyncio.run(run_specialist("academic", "put the ECAI deadline of 15 Nov AoE in my calendar", context))
    assert report == "Deadline converted."
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    tools = set(first["tools"])
    assert {"academic_search", "academic_references", "academic_zotero", "academic_latex_check", "academic_build",
            "academic_paper", "academic_matrix", "academic_integrity", "academic_review", "academic_venue",
            "compile_latex", "calendar_add_event"} <= tools
    assert not tools & {"delegate_parallel", "find_tools"}
    if "delegate_task" in tools:                                                  # nested delegation: writing only
        assert _enum(first) == ["writing"]
    system = first["messages"][0]["content"]
    assert 'You are CarlEgid\'s "Academic Research & Publishing" agent' in system
    assert "## Method (Academic Research & Publishing)" in system and "NOT FOUND" in system
    assert "Crossref (online)" in system and "latexmk" in system
    assert "Your scope: the research paper's workflow" in system
    result = json.dumps(second["messages"], ensure_ascii=False)
    assert "2026-11-16 11:59 UTC" in result and "deadlines_ECAI.ics" in result


# --------------------------------------------------------------------------- #
# Dependencies
# --------------------------------------------------------------------------- #

def test_missing_messages_per_os():
    from engine.domains.framework import dependencies

    for dep in _agent().dependencies:
        for os_name in ("linux", "windows", "macos"):
            text = dependencies.missing_message(dep, os_name)
            command = dependencies.install_command(dep, os_name)
            assert command and f"`{command}`" in text and "Do not install it yourself" in text and dep.licence in text
    deps = {d.key: d for d in _agent().dependencies}
    assert dependencies.install_command(deps["tex"], "windows") == "winget install MiKTeX.MiKTeX"
    assert dependencies.install_command(deps["pdffonts"], "linux") == "sudo apt install poppler-utils"
    assert dependencies.install_command(deps["zotero"], "macos") == "brew install --cask zotero"


def test_build_figure_chktex_and_class_say_not_installed(services, tmp_path, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.science.academic import tools as academic_tools
    from engine.domains.science.academic.tools import AcademicBuildTool, AcademicLatexCheckTool, AcademicPaperTool

    monkeypatch.setattr(dependencies, "_program", lambda target: "")
    monkeypatch.setattr(dependencies, "_agent_env_program", lambda python, target: "")
    monkeypatch.setattr(dependencies, "_agent_modules", lambda python, names: frozenset())
    main = samples.write_ceur_project(tmp_path / "paper")
    context = _context(services)
    out = _run(AcademicBuildTool(), {"path": str(main)}, context)
    assert not out.ok and "is not installed: ask the user to install it" in out.output and "TeX distribution" in out.output
    data = tmp_path / "res.csv"
    data.write_text("x,y\n1,2\n", encoding="utf-8")
    out = _run(AcademicPaperTool(), {"action": "figure", "data": str(data), "x": "x", "ys": ["y"]}, context)
    assert not out.ok and "Matplotlib is not installed" in out.output
    out = _run(AcademicLatexCheckTool(), {"action": "check", "path": str(main), "chktex": True}, context)
    assert out.ok and "ChkTeX is not installed" in out.output
    monkeypatch.setattr(academic_tools.common, "_class_installed", lambda cls: False)
    out = _run(AcademicPaperTool(), {"action": "template", "venue": "ieee", "title": "T"}, context)
    assert out.ok and "IEEEtran.cls is NOT installed" in out.output and "do not install it yourself" in out.output


def test_build_refuses_unsafe_tex_before_running(services, tmp_path, monkeypatch):
    from engine.domains.framework import dependencies
    from engine.domains.science.academic.tools import AcademicBuildTool

    monkeypatch.setattr(dependencies, "_program", lambda target: "/usr/bin/" + target.split("|")[0])
    folder = tmp_path / "paper"
    folder.mkdir()
    (folder / "main.tex").write_text("\\documentclass{article}\\begin{document}\\directlua{os.remove('x')}"
                                     "\\end{document}", encoding="utf-8")
    out = _run(AcademicBuildTool(), {"path": str(folder / "main.tex")}, _context(services))
    assert not out.ok and "\\directlua" in out.output and not (folder / "main.pdf").exists()


# --------------------------------------------------------------------------- #
# Online services
# --------------------------------------------------------------------------- #

def test_search_declared_before_contact_merged_and_cited(services, monkeypatch, public_dns):
    from engine.domains.science.academic.tools import AcademicSearchTool

    hosts = []

    def handler(request):
        hosts.append(request.url.host)
        if request.url.host == "api.openalex.org":
            return httpx.Response(200, json={"results": [samples.OPENALEX_WORK]})
        if request.url.host == "export.arxiv.org":
            return httpx.Response(200, content=samples.ARXIV_ATOM)
        return httpx.Response(200, json={"message": {"items": []}})

    _transport(monkeypatch, handler)
    events = []
    out = _run(AcademicSearchTool(), {"action": "search", "query": "attention", "sources": ["openalex", "arxiv"],
                                      "bibtex": True}, _context(services, interactive=False, events=events))
    assert out.ok and hosts == ["api.openalex.org", "export.arxiv.org"]
    assert "1 distinct works" in out.output and "cited 100000" in out.output and "from openalex, arxiv" in out.output
    assert "@misc{vaswani2017attention" in out.output and "[1] https://openalex.org/W2626778328" in out.output
    declared = json.dumps([getattr(e, "data", {}) for e in events], default=str)
    assert "OpenAlex (online)" in declared and "arXiv API (online)" in declared
    assert not [e for e in events if e.type == "permission_request"]


def test_verify_marks_a_fake_reference_not_found(services, tmp_path, monkeypatch, public_dns):
    from engine.domains.science.academic.tools import AcademicReferencesTool

    def handler(request):
        url = str(request.url)
        if "/works/10.1000/kipf" in url:
            return httpx.Response(200, json={"message": samples.CROSSREF_KIPF})
        if "api.crossref.org/works?" in url:
            return httpx.Response(200, json={"message": {"items": [samples.CROSSREF_KIPF]}})
        if "api.openalex.org/works?" in url:
            return httpx.Response(200, json={"results": []})
        return httpx.Response(404, json={})

    _transport(monkeypatch, handler)
    bib = tmp_path / "refs.bib"
    bib.write_text(samples.REFS.replace("year = {2017}", "year = {2017}, doi = {10.1000/kipf}")
                   + "@article{ghost2099, title = {Quantum sheaves cure every disease}, author = {Nobody, N}, "
                     "journal = {J}, year = {2099}}\n", encoding="utf-8")
    out = _run(AcademicReferencesTool(), {"action": "verify", "path": str(bib)}, _context(services))
    assert out.ok and "- kipf2017: VERIFIED" in out.output and "- ghost2099: NOT FOUND" in out.output
    assert "(2 NOT FOUND, 1 VERIFIED)" in out.output and "must not be cited" in out.output


# --------------------------------------------------------------------------- #
# The tools end to end
# --------------------------------------------------------------------------- #

def test_references_clean_writes_a_new_file_never_the_input(services, tmp_path):
    from engine.domains.science.academic.tools import AcademicReferencesTool

    bib = tmp_path / "refs.bib"
    original = samples.REFS + "@article{kipf_dup, title = {Semi-Supervised Classification with Graph Convolutional " \
                              "Networks}, author = {Kipf, T}, year = {2017}, journal = {ICLR}}\n"
    bib.write_text(original, encoding="utf-8")
    context = _context(services)
    first = _run(AcademicReferencesTool(), {"action": "clean", "path": str(bib), "merge": True}, context)
    second = _run(AcademicReferencesTool(), {"action": "clean", "path": str(bib)}, context)
    assert first.ok and "kipf_dup -> kipf2017" in first.output and "Duplicates" in first.output
    assert first.files[0].name == "refs_clean.bib" and second.files[0].name == "refs_clean_2.bib"
    assert bib.read_text(encoding="utf-8") == original
    converted = _run(AcademicReferencesTool(), {"action": "convert", "path": str(bib), "to": "ris"}, context)
    assert converted.ok and converted.files[0].read_text().count("TY  - ") == 3


def test_zotero_falls_back_to_the_database(services, tmp_path, monkeypatch):
    from engine.domains.science.academic.tools import AcademicZoteroTool

    def refused(request):
        raise httpx.ConnectError("connection refused", request=request)

    _transport(monkeypatch, refused)
    samples.make_zotero_db(tmp_path / "zotero.sqlite")
    services.settings.academic.zotero_data_dir = str(tmp_path)
    context = _context(services)
    out = _run(AcademicZoteroTool(), {"action": "export", "collection": "Thesis"}, context)
    assert out.ok and "1 items read from" in out.output and "(read-only)" in out.output
    assert "local API did not answer" in out.output
    assert "@inproceedings{bodnar2022sheaf," in out.files[0].read_text()
    api_only = _run(AcademicZoteroTool(), {"action": "collections", "source": "api"}, context)
    assert not api_only.ok and "Allow other applications" in api_only.output
    listed = _run(AcademicZoteroTool(), {"action": "collections"}, context)
    assert "Thesis (key COLL0001)" in listed.output


def test_latex_check_and_venue_on_a_ceur_sample(services, tmp_path):
    from engine.domains.science.academic.tools import AcademicLatexCheckTool

    main = samples.write_ceur_project(tmp_path / "paper")
    main.with_suffix(".log").write_text(samples.LOG, encoding="utf-8")
    samples.make_pdf(main.with_suffix(".pdf"), ["Sheaf layers", "Results", "References"], size=(595, 842))
    context = _context(services)
    out = _run(AcademicLatexCheckTool(), {"action": "check", "path": str(main)}, context)
    assert out.ok and "- ghost2099 at main.tex:20" in out.output and "- tab:missing at main.tex:20" in out.output
    assert "overfull hbox 12.3 pt at main.tex:24-25" in out.output and "never cited (1): unused2020" in out.output
    assert "undefined citation 'ghost2099' at main.tex:21" in out.output
    venue = _run(AcademicLatexCheckTool(), {"action": "venue", "path": str(main), "venue": "ceurart",
                                            "page_limit": 2, "count_references": False}, context)
    assert venue.ok and "ERROR: 3 pages up to page 3, where the references start: the limit is 2" in venue.output
    assert "ERROR: fonts not embedded: Helvetica" in venue.output
    assert "Note: one column only" in venue.output


def test_matrix_rejects_invented_quotes(services, tmp_path):
    from engine.domains.science.academic.tools import AcademicMatrixTool

    pdf = samples.make_pdf(tmp_path / "a.pdf", ["Intro", "Sheaf models improve accuracy on heterophilic graphs."])
    out = _run(AcademicMatrixTool(), {
        "papers": [{"id": "A", "path": str(pdf)}], "questions": ["Effect on heterophily?"],
        "cells": [{"paper": "A", "question": 1, "quote": "Sheaf models improve accuracy on heterophilic graphs",
                   "page": 2, "stance": "supports"},
                  {"paper": "A", "question": 1, "quote": "Sheaf models are always better than transformers"}]},
        _context(services))
    assert out.ok and "1 quotes verified in the sources, 1 rejected" in out.output
    assert "REJECTED (QUOTE NOT FOUND" in out.output
    table = next(f for f in out.files if f.suffix == ".md").read_text()
    assert "always better" not in table and "(p. 2, supports)" in table


def test_claims_and_rebuttal_and_self_review(services, tmp_path):
    from engine.domains.science.academic.tools import AcademicIntegrityTool, AcademicReviewTool

    main = samples.write_ceur_project(tmp_path / "paper")
    results = tmp_path / "results.csv"
    results.write_text("baseline,84.1234\n", encoding="utf-8")
    context = _context(services)
    out = _run(AcademicIntegrityTool(), {"action": "claims", "path": str(main), "sources": [str(results)]}, context)
    assert out.ok and "NOT TRACED 0.05 at main.tex:23" in out.output and "traced 84.12" in out.output
    assert "Citations NOT FOUND in the .bib: ghost2099" in out.output
    letter = _run(AcademicReviewTool(), {"action": "rebuttal", "comments": "Reviewer 1\n1. Weak baseline.\n"
                                                                          "2. Missing CI.", "format": "tex"}, context)
    assert letter.ok and "2 points from 1 review(s)" in letter.output and letter.files[0].suffix == ".tex"
    form = _run(AcademicReviewTool(), {"action": "self_review", "path": str(main), "venue": "ceurart"}, context)
    assert form.ok and "distinct citations 2; bibliography entries 2" in form.output


def test_overlap_tool(services, tmp_path):
    from engine.domains.science.academic.tools import AcademicIntegrityTool

    old = tmp_path / "old"
    old.mkdir()
    sentence = "graph neural networks propagate information along the edges of a graph and their depth is limited"
    (old / "paper2024.md").write_text(f"Intro. {sentence} by oversmoothing.", encoding="utf-8")
    new = tmp_path / "new.md"
    new.write_text(f"In this work {sentence} so we propose sheaves.", encoding="utf-8")
    context = _context(services)
    out = _run(AcademicIntegrityTool(), {"action": "overlap", "path": str(new), "against": [str(old)]}, context)
    assert out.ok and "paper2024.md:" in out.output and "16 words" in out.output
    assert not _run(AcademicIntegrityTool(), {"action": "overlap", "path": str(new)}, context).ok   # nothing set


def test_cfp_declared_and_parsed(services, monkeypatch, public_dns):
    from engine.domains.science.academic.tools import AcademicVenueTool

    _transport(monkeypatch, lambda request: httpx.Response(200, text=samples.WIKICFP_PAGE))
    events = []
    out = _run(AcademicVenueTool(), {"action": "cfp", "query": "ECAI"}, _context(services, events=events))
    assert out.ok and "ECAI 2026" in out.output and "deadline Apr 15, 2026" in out.output
    assert "WikiCFP (online)" in json.dumps([getattr(e, "data", {}) for e in events], default=str)
