"""
The "Bioinformatics" domain agent (engine/domains/science/bioinformatics/agent.py) in the domain-agent framework:

  - the declaration is valid and built in; offered on its Italian / English triggers, its file formats (attached and
    written) and "@bioinformatics", never on near misses (a pasta recipe, voice cloning, the Golden Gate bridge...);
  - ChatRunner, multi-turn: unrelated turns byte-identical to agent.domain_agents off; a matching turn offers it with
    the same enum and turn note in every request; the next unrelated turn is back to identical;
  - a delegated run: its own tools (no delegation), the playbook, a result COMPUTED by bio_sequence; a library analysis
    through the real sandboxed helper in an agent environment (when one with Biopython exists);
  - dependencies: the install message of each declared dependency for Linux / Windows / macOS, the tools returning
    "not installed" (a library, a program), the per-OS install hints (native build or WSL on Windows);
  - programs: a job runs sandboxed in a new outputs folder with its version and provenance; the free-disk check
    refuses BEFORE anything runs; the user's input file is untouched;
  - files: readers through bio_read, new files only (never overwritten) through bio_export;
  - access: a network user never gets the agent nor its main-loop tool; the main-loop tool bio_quick is keyword-only
    (never a semantic extra); only read-only tools run without a dialog; bio_run needs computer access.
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.unit.agents.chat.test_agents_turns import first_request, setup, stable, stable_without_summary
from tests.unit.sandbox.helpers.pylib.test_astronomy_engine import find_python
from tests.unit.domains.science.bioinformatics.test_bioinformatics_engine import GENBANK, GFP, GFP_PROTEIN, _abif
from tests.unit.domains.framework.test_framework_on_demand import _enum, _requests, _turn, _whole, fake_services
from tests.unit.agents.chat.test_workflow_examples import MODEL, call

BIO_PY = find_python("Bio")
needs_biopython = pytest.mark.skipif(BIO_PY is None, reason="no Python with Biopython")


@pytest.fixture(autouse=True)
def fresh_dependencies():
    from engine.domains.framework import dependencies
    dependencies.clear_cache()
    yield
    dependencies.clear_cache()


def agent():
    from engine.domains.framework import registry
    return registry.get("bioinformatics")


def context_for(services, conversation_id="bio-chat", restricted=False, events=None, computer_access=True):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        if events is not None:
            events.append(event)

    return ToolContext(conversation_id=conversation_id, model_name=MODEL, services=services, emit=emit,
                       restricted=restricted, computer_access=computer_access)


def run(tool, arguments, context):
    return asyncio.run(tool.run(arguments, context))


# --------------------------------------------------------------------------- #
# Declaration and offering
# --------------------------------------------------------------------------- #

def test_declaration_valid_and_built_in():
    from engine.domains.framework import registry

    assert "engine.domains.science.bioinformatics.agent" in registry.BUILTIN_MODULES
    assert list(registry.BUILTIN_MODULES) == sorted(registry.BUILTIN_MODULES)
    declared = agent()
    assert declared is not None and registry.validate(declared) == []
    assert declared.owner_only and declared.playbook
    tools = {factory().name: factory() for factory in declared.agent_tools + declared.main_tools}
    for name in declared.auto_tools:                                  # only read-only tools run without a dialog
        assert tools[name].read_only, name
    for name in ("bio_export", "bio_analysis", "bio_run"):
        assert not tools[name].read_only and name not in declared.auto_tools
    assert tools["bio_run"].group == "code"                           # programs only with computer access
    assert not any(s.consent for s in declared.online) and {s.key for s in declared.online} == {
        "ncbi", "uniprot", "ensembl", "rcsb_pdb", "alphafold_db"}
    assert "GOLDEN RULE" in declared.playbook


def _decide(text, files=None):
    from engine.domains.framework import on_demand
    from engine.domains.framework import registry

    settings = SimpleNamespace(agent=SimpleNamespace(domain_agents=True, domain_agents_disabled=[]))
    candidates = [c for c in registry.candidates(settings, restricted=False) if c.name == "bioinformatics"]
    on_demand._vectors.clear()
    decision = asyncio.run(on_demand.decide(fake_services(), candidates, text, files=files or []))
    return {o.name: o.reason for o in decision.offered}.get("bioinformatics")


@pytest.mark.parametrize("text", [
    "progetta i primer per amplificare l'esone 3", "fammi la mappa di restrizione di questo plasmide",
    "calcola il complemento inverso di questa sequenza di DNA", "costruisci un albero filogenetico da queste sequenze",
    "analisi di espressione differenziale sui miei conteggi RNA-seq", "ottimizzazione dei codoni per E. coli",
    "qual è la temperatura di melting di questo primer?", "chiamata delle varianti sul genoma del ceppo",
    "design primers for this gene", "run a multiple sequence alignment with MAFFT", "plan a Gibson assembly",
    "golden gate assembly of three parts", "analyse my single-cell RNA data with scanpy",
    "compute ddCt for my qPCR plate", "map the reads with minimap2 and call variants with bcftools",
    "write a Snakemake workflow for read QC", "what is the isoelectric point of this protein?",
])
def test_offered_on_triggers(text):
    assert _decide(text) == "trigger", text


@pytest.mark.parametrize("text", [
    "ricetta della pasta al pomodoro", "voice cloning of my recordings", "visit the Golden Gate bridge",
    "clone this git repository", "fammi un riassunto della riunione", "convert this csv file to json",
    "a painting by Seurat", "i primer per la pittura del muro", "the blast of the explosion",
    "tradurre questa frase in inglese", "che tempo fa domani a Bologna?",
])
def test_not_offered_on_near_misses(text):
    assert _decide(text) is None, text


def test_offered_on_file_formats_and_mention():
    assert _decide("look at this", files=["reads_R1.fastq.gz"]) == "file"
    assert _decide("open pUC19.gb and list the features") == "file"
    assert _decide("check the trace sample12.ab1") == "file"
    assert _decide("draw tree.nwk") == "file"
    assert _decide("what is inside plasmid.dna", files=["plasmid.dna"]) == "file"
    assert _decide("@bioinformatics help me") == "mention"
    assert _decide("open contacts.vcf") is None                       # a vCard is not a variant file


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

def _only_bioinformatics(services):
    """The other built-in domain agents stay out of the ChatRunner tests (bag-of-words embeddings are noise)."""
    from engine.domains.framework import registry

    services.settings.agent.domain_agents_disabled = sorted(registry.domain_names() - {"bioinformatics"})


def _with_delegation(services):
    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("search_code", "read_file", "write_file", "delegate_task")]
    return select


def test_unrelated_turns_byte_identical_relevant_turns_offered(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_bioinformatics(services)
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
    assert "bioinformatics" not in _enum(plain)

    for message, reason in (("progetta i primer per questo gene", "trigger"),
                            ("open construct.gb and check it", "file"),
                            ("@bioinformatics what can you do?", "mention")):
        start = len(seen)
        _turn(runner, fake, chat, message,
              scripts=[call("read_file", path="calc.py"), {"message": {"content": "Ok."}, "done": True}])
        requests = _requests(seen, start)
        assert all("bioinformatics" in _enum(r) for r in requests) and len({r["schemas"] for r in requests}) == 1
        notes = {json.dumps(r["messages"][0], ensure_ascii=False) for r in requests}
        assert len(notes) == 1                                       # the same stable prompt in every request
        everything = json.dumps(requests[0]["messages"], ensure_ascii=False)
        assert "- bioinformatics: domain agent (Bioinformatics): bioinformatics: DNA, RNA" in everything
        run_ = runner.task_store.runs(chat["id"])[-1]
        decision = next(e for e in runner.task_store.events(run_["id"]) if e.get("type") == "on_demand_agents")
        assert {o["name"]: o["reason"] for o in decision["offered"]}["bioinformatics"] == reason

    start = len(seen)
    _turn(runner, fake, chat, unrelated)
    after = first_request(seen, start)
    assert after["schemas"] == off["schemas"]
    assert stable_without_summary(after["messages"][0]["content"], *ids) == stable(off["messages"][0]["content"], *ids)


def test_network_user_never_gets_the_agent(services, tmp_path, monkeypatch):
    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    _only_bioinformatics(services)
    services.tool_selector.select = _with_delegation(services)
    conversation = services.conversations.create_conversation(model=MODEL, user_id="lan-user")
    _turn(runner, fake, conversation, "progetta i primer per questo gene", user_id="lan-user",
          restricted=True, computer_access=False)
    request = first_request(seen, 0)
    assert "bioinformatics" not in json.dumps(request["messages"]) and '"bioinformatics"' not in request["schemas"]


# --------------------------------------------------------------------------- #
# Delegated runs
# --------------------------------------------------------------------------- #

def _specialist_context(services, conversation, project):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation["id"], model_name=MODEL, services=services, emit=emit,
                       project_root=project)


def test_delegated_run_computes_with_its_own_tools(services, tmp_path, monkeypatch):
    from engine.domains.framework import registry
    from engine.agents.specialists.specialist_runner import run_specialist

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    registry.install(services)
    conversation = services.conversations.create_conversation(model=MODEL)
    context = _specialist_context(services, conversation, project)
    start = len(seen)
    fake.scripts = [call("bio_sequence", operation="protein_properties", sequence=GFP),
                    {"message": {"content": "GFP: 26.9 kDa."}, "done": True}]
    report, _ = asyncio.run(run_specialist("bioinformatics", "mass and pI of GFP", context))
    assert report == "GFP: 26.9 kDa."
    # The request after the tool call (on the 8k test model a compaction side question may come in between)
    first, second = seen[start], next(c for c in seen[start + 1:] if any(m["role"] == "tool" for m in c["messages"]))
    assert {"bio_sequence", "bio_read", "bio_cloning", "bio_lab", "bio_stats", "bio_export", "bio_analysis",
            "bio_run", "science_db"} <= set(first["tools"])
    assert not {"delegate_task", "delegate_parallel", "find_tools"} & set(first["tools"])
    system = first["messages"][0]["content"]
    assert 'You are CarlEgid\'s "Bioinformatics" agent' in system and "the model never computes" in system
    assert "## Online services" in system and "UniProt" in system and "## Tools on this computer" in system
    assert "SnapGene .dna (read)" in system
    result = json.dumps(second["messages"], ensure_ascii=False)
    assert "26911.0471" in result and "computed by CarlEgid" in result


def test_bio_run_hidden_without_computer_access(services):
    from engine.domains.framework import registry

    context = context_for(services, computer_access=False)
    built = registry.domain_run("bioinformatics", context)
    assert "bio_run" not in {tool.name for tool in built.extra_tools}
    assert "bio_sequence" in {tool.name for tool in built.extra_tools}


@needs_biopython
def test_library_analysis_through_the_sandboxed_helper(services, monkeypatch):
    from engine.domains.science.bioinformatics.tools import BioAnalysisTool

    monkeypatch.setattr(services.settings.agent, "python_executable", Path(BIO_PY))
    result = run(BioAnalysisTool(), {"operation": "pairwise_align",
                                     "args": {"a": "ACGTACGTTT", "b": "ACGTTCGTT"}}, context_for(services))
    assert result.ok, result.output
    assert '"identities": 8' in result.output and '"identity_percent": 80.0' in result.output
    assert "biopython" in result.output and "agent's Python, sandboxed, offline" in result.output


# --------------------------------------------------------------------------- #
# Dependencies
# --------------------------------------------------------------------------- #

def test_every_dependency_has_an_install_message_per_os():
    from engine.domains.framework.dependencies import applies, missing_message

    for dep in agent().dependencies:
        for os_name in ("linux", "windows", "macos"):
            if not applies(dep, os_name):
                continue
            text = missing_message(dep, os_name)
            assert f"{dep.label} is not installed" in text and "Do not install it yourself" in text
            assert ("`" in text) or ("Download:" in text), (dep.key, os_name)
            assert dep.licence in text
    samtools = next(d for d in agent().dependencies if d.key == "samtools")
    assert "bioconda samtools" in missing_message(samtools, "linux") and "WSL" in missing_message(samtools, "windows")
    blast = next(d for d in agent().dependencies if d.key == "blast")
    assert "win64.exe" in missing_message(blast, "windows")             # the native Windows build when there is one


def test_missing_library_and_program_are_reported(services, monkeypatch, tmp_path):
    from engine.domains.framework import dependencies
    from engine.domains.science.bioinformatics.tools import BioAnalysisTool, BioRunTool

    monkeypatch.setattr(dependencies, "_agent_modules", lambda python, names: frozenset())
    analysis = run(BioAnalysisTool(), {"operation": "deseq2", "args": {}}, context_for(services))
    assert not analysis.ok and "PyDESeq2 is not installed: ask the user to install it" in analysis.output
    monkeypatch.setattr(dependencies, "_program", lambda target: "")
    monkeypatch.setattr(dependencies, "_agent_env_program", lambda python, target: "")
    job = run(BioRunTool(), {"program": "iqtree2", "args": ["-s", "a.fasta"]}, context_for(services))
    assert not job.ok and "IQ-TREE 2 is not installed" in job.output
    assert not (context_for(services).workspace / "outputs").exists() or not list(
        (context_for(services).workspace / "outputs").glob("bio_*"))
    unknown = run(BioRunTool(), {"program": "rm", "args": ["-rf", "/"]}, context_for(services))
    assert not unknown.ok and "not one the agent runs" in unknown.output


def test_primer_design_falls_back_to_the_builtin_design(services, monkeypatch):
    from engine.domains.science.bioinformatics import jobs
    from engine.domains.science.bioinformatics.tools import BioCloningTool

    monkeypatch.setattr(jobs, "executable", lambda name, settings=None: "")
    result = run(BioCloningTool(), {"operation": "design_primers", "sequence": GFP,
                                    "args": {"target_start": 300, "target_end": 400, "pairs": 2}},
                 context_for(services))
    assert result.ok and "CarlEgid built-in" in result.output and "not installed (built-in design used)" in result.output


# --------------------------------------------------------------------------- #
# Programs as jobs
# --------------------------------------------------------------------------- #

def _fake_program(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    script = folder / "samtools"
    script.write_text("#!/bin/sh\nif [ \"$1\" = \"--version\" ]; then echo 'samtools 1.99'; exit 0; fi\n"
                      "echo \"stats of $2\" > result.txt\necho done\n")
    script.chmod(0o755)
    return script


@pytest.mark.skipif(os.name == "nt", reason="POSIX shell script as the fake program")
def test_program_job_with_version_and_provenance(services, monkeypatch, tmp_path):
    from engine.domains.framework import dependencies
    from engine.domains.science.bioinformatics import jobs
    from engine.domains.science.bioinformatics.tools import BioRunTool

    program = _fake_program(tmp_path / "tools" / "bin")
    monkeypatch.setattr(dependencies, "_program", lambda target: str(program) if "samtools" in target else "")
    monkeypatch.setattr(jobs, "executable", lambda name, settings=None: str(program))
    data = tmp_path / "input" / "reads.bam"
    data.parent.mkdir()
    data.write_bytes(b"BAM\x01fake")
    context = context_for(services)
    result = run(BioRunTool(), {"program": "samtools", "args": ["stats", str(data)], "inputs": [str(data)]}, context)
    assert result.ok, result.output
    assert "samtools finished (exit 0); version: samtools 1.99" in result.output
    folder = context.workspace / "outputs" / "bio_samtools"
    provenance = json.loads((folder / "provenance.json").read_text())
    assert provenance["version"] == "samtools 1.99" and provenance["network"] == "off"
    assert provenance["inputs"][0]["sha256"] and provenance["outputs"] == ["result.txt"]
    assert (folder / "result.txt").read_text().startswith("stats of")
    assert data.read_bytes() == b"BAM\x01fake"                             # the user's file untouched
    again = run(BioRunTool(), {"program": "samtools", "args": ["stats", str(data)], "inputs": [str(data)]}, context)
    assert again.ok and (context.workspace / "outputs" / "bio_samtools_2" / "provenance.json").exists()


def test_disk_check_refuses_before_running(services, monkeypatch, tmp_path):
    from engine.domains.framework import dependencies
    from engine.domains.science.bioinformatics import jobs
    from engine.domains.science.bioinformatics.tools import BioRunTool

    monkeypatch.setattr(dependencies, "_program", lambda target: "/usr/bin/samtools")
    monkeypatch.setattr(jobs, "executable", lambda name, settings=None: "/usr/bin/samtools")
    monkeypatch.setattr(jobs, "disk_check", lambda inputs, folder, settings=None: {
        "ok": False, "text": "Disk: 0.10 GB free, needed 3.00 GB"})

    async def never(*args, **kwargs):
        raise AssertionError("nothing may run")

    import engine.sandbox.core as sandbox
    monkeypatch.setattr(sandbox.runner, "run_sandboxed", never)
    data = tmp_path / "big.bam"
    data.write_bytes(b"x")
    context = context_for(services)
    result = run(BioRunTool(), {"program": "samtools", "args": ["sort", str(data)], "inputs": [str(data)]}, context)
    assert not result.ok and "not enough free disk" in result.output and "nothing was written" in result.output
    assert not list((context.workspace / "outputs").glob("bio_*"))


# --------------------------------------------------------------------------- #
# Files
# --------------------------------------------------------------------------- #

def test_read_files_and_clone_from_a_genbank(services, tmp_path):
    from engine.domains.science.bioinformatics.tools import BioCloningTool, BioReadTool, BioSequenceTool

    (tmp_path / "p.gb").write_text(GENBANK)
    context = context_for(services)
    read = run(BioReadTool(), {"path": str(tmp_path / "p.gb")}, context)
    assert read.ok and '"topology": "circular"' in read.output and '"label": "Plac"' in read.output
    digest = run(BioCloningTool(), {"operation": "digest", "path": str(tmp_path / "p.gb"),
                                    "args": {"enzymes": ["DraI"]}}, context)
    assert digest.ok and '"topology": "circular"' in digest.output
    trace = tmp_path / "s.ab1"
    trace.write_bytes(_abif("NNACGTACGTACGTACGTACGTNN", [5, 5] + [40] * 20 + [3, 3], "s1"))
    sanger = run(BioReadTool(), {"path": str(trace)}, context)
    assert sanger.ok and '"trimmed_region": "3-22"' in sanger.output
    translated = run(BioSequenceTool(), {"operation": "translate", "sequence": GFP, "args": {"to_stop": True}},
                     context)
    assert translated.ok and GFP_PROTEIN in translated.output
    bad = run(BioSequenceTool(), {"operation": "translate"}, context)
    assert not bad.ok and "give a sequence or a path" in bad.output


def test_export_writes_new_files_only(services):
    from engine.domains.science.bioinformatics.tools import BioExportTool

    context = context_for(services)
    args = {"name": "pGFP", "sequence": GFP, "circular": True,
            "features": [{"type": "CDS", "start": 1, "end": len(GFP), "label": "GFP"}]}
    first = run(BioExportTool(), {"operation": "genbank", "args": args}, context)
    second = run(BioExportTool(), {"operation": "genbank", "args": args}, context)
    assert first.ok and second.ok and first.files[0] != second.files[0]
    assert first.files[0].read_text().startswith("LOCUS       pGFP")
    plate = run(BioExportTool(), {"operation": "plate_layout", "args": {"samples": ["a", "b"], "replicates": 2}},
                context)
    assert plate.ok and plate.files[0].read_text().splitlines()[0] == "well,content"
    environment = run(BioExportTool(), {"operation": "environment", "args": {"programs": ["samtools", "iqtree2"]}},
                      context)
    assert "  - bioconda" in environment.files[0].read_text() and "  - iqtree" in environment.files[0].read_text()
    outside = run(BioExportTool(), {"operation": "genbank", "args": {**args, "features": [
        {"type": "CDS", "start": 1, "end": 99999}]}}, context)
    assert not outside.ok and "outside the sequence" in outside.output


def test_sensitive_paths_ask_first(services):
    from engine.domains.science.bioinformatics.tools import BioReadTool

    assert BioReadTool().requires_confirmation({"path": "~/.ssh/id_rsa"}, context_for(services))
    assert not BioReadTool().requires_confirmation({"path": "/tmp/reads.fasta"}, context_for(services))


# --------------------------------------------------------------------------- #
# Main-loop tool and access
# --------------------------------------------------------------------------- #

def test_main_loop_tool_keyword_only_owner_only(services):
    from engine.tools.framework.access_guard import check_restricted_call

    tool = services.tools.get("bio_quick")
    assert tool is not None and tool.keyword_only and tool.owner_only
    selector = services.tool_selector
    for text in ("reverse complement of ATGCCG", "dammi il complemento inverso di ATGC",
                 "translate this sequence ATGAAATAG", "what is the GC content of ACGT?",
                 "punto isoelettrico di MKVL", "melting temperature of this primer ACGTACGTAC"):
        assert "bio_quick" in selector._optional_keyword_tools(text.lower()), text
    for text in ("reverse the list", "translate this sentence into English", "what is the temperature today?",
                 "plan a trip to the sea"):
        assert "bio_quick" not in selector._optional_keyword_tools(text.lower()), text
    assert services.permissions.policy_for("bio_quick") == "auto"
    assert services.permissions.policy_for("bio_run") != "auto"
    refusal = asyncio.run(check_restricted_call(tool, {}, context_for(services, restricted=True)))
    assert refusal and "reserved to the owner" in refusal
    quick = run(tool, {"operation": "reverse_complement", "sequence": "ATGCCG"}, context_for(services))
    assert quick.ok and "CGGCAT" in quick.output


def test_semantic_selection_never_adds_the_main_tool(services):
    import numpy as np

    selector = services.tool_selector
    names = [tool.name for tool in services.tools.all()]
    matrix = np.zeros((len(names), 4), dtype=np.float32)
    matrix[:, 1] = 1.0
    matrix[names.index("bio_quick")] = [1.0, 0.0, 0.0, 0.0]
    selector._names, selector._matrix = names, matrix

    async def embed(model, texts):
        return [[1.0, 0.0, 0.0, 0.0] for _ in texts]

    services.ollama.embed = embed
    chosen = asyncio.run(selector.select("tell me something nice about genes", computer_access=True))
    assert "bio_quick" not in [t.name for t in chosen]
