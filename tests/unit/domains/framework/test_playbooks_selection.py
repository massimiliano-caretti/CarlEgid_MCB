"""
Domain playbooks (engine/domains/framework/playbooks.py): selection by keywords (several languages) and attachments,
no false alarms on ordinary requests, only installed libraries named, cached probing of the agent's environment.
No heavy library is needed: the availability is mocked.
"""

from __future__ import annotations

import asyncio
import subprocess
from types import SimpleNamespace

import pytest

from engine.domains.framework import playbooks as dp

EVERYTHING = frozenset({f"py:{m}" for m in dp.module_names()} | {f"bin:{p}" for p in dp.program_names()})


@pytest.mark.parametrize("text, domain", [
    ("Run scanpy QC and Leiden clustering on this single-cell dataset", dp.BIO),
    ("espressione differenziale RNA-seq con DESeq2 e arricchimento funzionale", dp.BIO),
    ("align these reads with minimap2 and call variants", dp.BIO),
    ("costruisci una filogenia con MAFFT", dp.BIO),
    ("run BLAST+ on these sequences", dp.BIO),
    ("train a random forest with cross-validation", dp.DATA),
    ("fai un test statistico e calcola il p-value con la dimensione dell'effetto", dp.DATA),
    ("validación cruzada de un modelo de regresión logística", dp.DATA),
    ("fotometria di apertura su questa immagine FITS", dp.ASTRO),
    ("download the TESS light curve of this star", dp.ASTRO),
    ("cross-match these sources with SIMBAD", dp.ASTRO),
    ("courbe de lumière d'une exoplanète", dp.ASTRO),
    ("spettro FTIR: assegna le bande ai numeri d'onda", dp.FTIR),
    ("baseline correction of this infrared spectrum (cm-1)", dp.FTIR),
    ("normalizzazione della colorazione H&E di vetrini istologici", dp.HISTO),
    ("Macenko stain normalization on a whole-slide image", dp.HISTO),
])
def test_domains_detected_in_several_languages(text, domain):
    assert domain in dp.detect_domains(text)


@pytest.mark.parametrize("text", [
    "ciao come stai", "fix the bug in calc.py", "write a long research report about the history of rome please",
    "il mio notebook è lento", "I had a blast at the party", "analizza questo file csv", "the train to Rome is late",
    "there is a memory leakage in my app", "Raman is my friend", "show the fits of the model", "rename the files",
    "what does average do in calc.py?", "sam and bam are my cats", "the spectrum of opinions",
])
def test_ordinary_requests_match_no_domain(text):
    assert dp.detect_domains(text) == []


def test_attachments_select_the_domain_and_count_more_than_a_keyword():
    assert dp.detect_domains("what is in this file?", ["reads_R1.fastq.gz"]) == [dp.BIO]
    assert dp.detect_domains("look", ["image.FITS"]) == [dp.ASTRO]
    assert dp.detect_domains("look", ["sample.jdx"]) == [dp.FTIR]
    assert dp.detect_domains("look", ["slide.svs"]) == [dp.HISTO]
    assert dp.detect_domains("look", ["calls.vcf.gz", "notes.txt"]) == [dp.BIO]
    assert dp.detect_domains("look", ["report.pdf", "data.csv"]) == []
    # a slide attached outweighs one data-science keyword; at most MAX_DOMAINS domains
    assert dp.detect_domains("compute a p-value", ["slide.ndpi"])[0] == dp.HISTO
    assert len(dp.detect_domains("p-value FTIR", ["a.fits", "b.svs", "c.bam"])) == dp.MAX_DOMAINS


def test_render_names_only_what_is_installed():
    full = dp.render(dp.BIO, EVERYTHING)
    assert "pydeseq2" in full and "gseapy" in full and "minimap2" in full and "scanpy" in full
    bare = dp.render(dp.BIO, frozenset())
    for name in ("pydeseq2", "gseapy", "minimap2", "samtools", "bcftools", "scanpy", "pysam", "Bio.", "MAFFT",
                 "Installed for"):
        assert name not in bare, name
    assert "Benjamini-Hochberg" in bare                               # the method survives without the library
    only_bcftools = dp.render(dp.BIO, frozenset({"bin:bcftools"}))
    assert "bcftools view" in only_bcftools and "Installed for run_python / run_shell: bcftools." in only_bcftools
    astro = dp.render(dp.ASTRO, frozenset({"py:astropy"}))          # an agent's section: as written, installed line
    assert "astropy.units" in astro and astro.endswith("\nInstalled for run_python / run_shell: astropy.")


@pytest.mark.parametrize("key, owner", [(dp.ASTRO, "physics"), (dp.HISTO, "biology"), (dp.FTIR, "chemistry")])
def test_an_owned_topic_reads_its_method_from_the_agent_file(key, owner):
    """One registry (I173): the method is the "## Method guide: <title>" section of the owner's <name>.md."""
    from engine.domains.framework import on_demand, registry

    playbook = dp.BY_KEY[key]
    assert playbook.in_agent and playbook.owner == owner and playbook.steps == ()
    assert on_demand.TOPIC_AGENTS[key] == owner
    section = dp.agent_section(playbook)
    assert section.startswith("- ") and "## " not in section
    assert f"{dp.GUIDE_HEADING}{playbook.title}\n{section}" in registry.playbook_text(registry.get(owner))
    assert dp.render(key, frozenset()) == f"{dp.GUIDE_HEADING}{playbook.title}\n{section}"


def test_every_topic_owner_is_a_built_in_agent():
    from engine.domains.framework import registry

    assert set(dp.OWNERS) == set(dp.BY_KEY)
    assert all(registry.get(owner) is not None for owner in dp.OWNERS.values())


def test_every_guide_is_compact():
    for key in dp.BY_KEY:
        assert len(dp.render(key, EVERYTHING)) < 2000                 # ~500 tokens at most: small contexts
    assert dp.section([], EVERYTHING) == ""
    both = dp.section([dp.ASTRO, dp.DATA], EVERYTHING, notebook=True)
    assert both.startswith("## Method guide: astrophysics") and both.endswith(dp.NOTEBOOK_NOTE)


def test_notebook_request_needs_more_than_the_word_notebook():
    assert dp.wants_notebook("also give me a reproducible notebook")
    assert dp.wants_notebook("salva tutto in un notebook jupyter")
    assert dp.wants_notebook("export as .ipynb")
    assert not dp.wants_notebook("il mio notebook si scalda")
    assert not dp.wants_notebook("write it in my notebook")


def test_probe_parses_the_subprocess_and_is_cached(monkeypatch):
    calls = []

    def fake_run(argv, **kwargs):
        calls.append(argv)
        return SimpleNamespace(stdout="scanpy 1\nastropy 0\nnumpy 1\n", returncode=0)

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr("engine.core.platform.program_paths.which", lambda name: "/x/samtools" if name == "samtools" else None)
    dp.clear_cache()
    first = dp.available("/fake/python")
    assert {"py:scanpy", "py:numpy", "bin:samtools"} <= first and "py:astropy" not in first
    assert dp.available("/fake/python") is first and len(calls) == 1   # cached
    assert calls[0][0] == "/fake/python" and "scanpy" in calls[0]
    dp.clear_cache()


def test_probe_failure_means_nothing_installed(monkeypatch):
    def broken(*args, **kwargs):
        raise OSError("no interpreter")

    monkeypatch.setattr(subprocess, "run", broken)
    assert dp.probe_modules("/missing/python", ["numpy"]) == frozenset()


def _services(playbooks=True, checks=False, attachments=()):
    agent = SimpleNamespace(domain_playbooks=playbooks, domain_checks=checks, python_executable="/fake/python")
    conversations = SimpleNamespace(list_messages=lambda cid: [
        {"role": "user", "content": "x", "attachments": [{"name": n} for n in attachments]}])
    return SimpleNamespace(settings=SimpleNamespace(agent=agent), conversations=conversations)


def test_for_turn_switches(monkeypatch):
    monkeypatch.setattr(dp, "available", lambda python: EVERYTHING)
    text, turn = asyncio.run(dp.for_turn(_services(), "c", "fotometria FITS con astropy", active=True))
    assert text.startswith("## Method guide: astrophysics") and turn.domains == [dp.ASTRO] and not turn.checks
    assert asyncio.run(dp.for_turn(_services(), "c", "ciao", active=True)) == ("", None)
    assert asyncio.run(dp.for_turn(_services(), "c", "fotometria FITS", active=False)) == ("", None)
    assert asyncio.run(dp.for_turn(_services(False, False), "c", "fotometria FITS", active=True)) == ("", None)
    # checks only: no guide in the prompt, the turn is still observed
    text, turn = asyncio.run(dp.for_turn(_services(False, True), "c", "fotometria FITS", active=True))
    assert text == "" and turn.checks and not turn.notebook
    # an attached file of the message selects the domain
    text, turn = asyncio.run(dp.for_turn(_services(attachments=["slide.svs"]), "c", "describe it", active=True))
    assert "H&E histology" in text and "Health data" in text
    text, turn = asyncio.run(dp.for_turn(_services(), "c", "RNA-seq DESeq2, then a reproducible notebook", active=True))
    assert turn.notebook and text.endswith(dp.NOTEBOOK_NOTE)
