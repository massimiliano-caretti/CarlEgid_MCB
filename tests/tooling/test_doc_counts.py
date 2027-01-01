"""
scripts/dev/doc_counts.py: the counts the docs state (domain agents, their families, the built-in specialists) come
from the registry; a living doc of the dev tree that states another number fails here, and every sync stamps the
real numbers into the export's hand-written README and manual (where the public README said 44 while 46 loaded).
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
SCRIPTS = PROJECT / "scripts" / "dev"


def _module(name: str):
    spec = importlib.util.spec_from_file_location(f"script_{name}", SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_counts_are_the_registry_and_the_md_files_of_the_domain_agents():
    from engine.agents.specialists.specialists import ORDER
    from engine.domains.framework import registry

    real = _module("doc_counts").counts()
    assert real["domain_agents"] == len(registry.all_agents()) == len(registry.BUILTIN_MODULES)
    files = {path.parent for path in (PROJECT / "engine" / "domains").glob("*/*/*.md")
             if (path.parent / "agent.py").is_file()}
    built_in = {PROJECT.joinpath(*module.split(".")[:-1]) for module in registry.BUILTIN_MODULES}
    assert built_in <= files                           # every built-in agent is one <name>.md folder
    assert real["families"] == len({path.parent.name for path in built_in}) and real["specialists"] == len(ORDER)


def test_no_living_doc_of_the_dev_tree_states_a_stale_count():
    counts = _module("doc_counts")
    paths = counts.living_docs()
    assert PROJECT / "README.md" in paths
    assert counts.report(paths, counts.counts(), PROJECT) == []


def test_a_stale_count_is_found_and_stamped_and_section_numbers_are_left():
    counts = _module("doc_counts")
    real = {"domain_agents": 46, "families": 7, "specialists": 6}
    text = ("| **44 domain agents** | ...\n- 44 domain agents in six families\n## 4.9 Specialists and team mode\n"
            "- [4.11 Domain agents](#411)\nSeven specialists help.\nthe 46 domain agents and 6 specialists\n")
    assert [said for _, said, _ in counts.stale(text, real)] == [
        "44 domain agents", "44 domain agents", "domain agents in six families", "Seven specialists"]
    fixed = counts.stamp(text, real)
    assert counts.stale(fixed, real) == []
    assert "| **46 domain agents** |" in fixed and "46 domain agents in seven families" in fixed
    assert "## 4.9 Specialists" in fixed and "[4.11 Domain agents]" in fixed and "Six specialists help." in fixed
    dated = PROJECT / "docs" / "REVIEW_2026-10-11.md"
    assert dated not in counts.living_docs()            # a dated review records the state of its day


def test_a_sync_stamps_the_counts_into_the_export_readme_and_manual(tmp_path, monkeypatch):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "settings.yaml").write_text("#  CarlEgid_MCB - configuration\n", encoding="utf-8")
    (tmp_path / "docs" / "manual").mkdir(parents=True)
    (tmp_path / "README.md").write_text("44 domain agents in seven families\n", encoding="utf-8")
    (tmp_path / "docs" / "manual" / "04.md").write_text("Each of the 44 domain agents\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(SCRIPTS))
    sync = _module("sync_export")
    monkeypatch.setattr(sync, "EXP", tmp_path)
    monkeypatch.setattr(sync, "changes", lambda base: [])
    monkeypatch.setattr(sys, "argv", ["sync_export.py", "HEAD"])
    sync.main()
    counts = _module("doc_counts")
    real = counts.counts()
    readme, manual = (tmp_path / "README.md").read_text(), (tmp_path / "docs" / "manual" / "04.md").read_text()
    assert readme.startswith(f"{real['domain_agents']} domain agents in ") and counts.stale(readme, real) == []
    assert manual == f"Each of the {real['domain_agents']} domain agents\n"
