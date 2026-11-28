"""
UNS-13 (c): the owner's base instructions and chat template per model (engine/llm/catalogue/model_overrides.py), the
stable-prompt section they become (engine/agents/prompts/caller_instructions.py) and the llama-server argument of a
template (engine/llm/backends/llamacpp/local_models.py local_args).

  - no file (the default) = no override: "" everywhere, no section, no argument;
  - every save is a version; the same active text again adds none; back to default keeps every version and any of
    them can be made active again (never lost);
  - the section is added after the rules, never a replacement; the template file follows the active version.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from engine.agents.prompts.caller_instructions import model_section, with_model_section
from engine.llm.backends.llamacpp.local_models import LocalModel, local_args
from engine.llm.catalogue.model_overrides import CHAT_TEMPLATE, SYSTEM_PROMPT, ModelOverrides, overrides_for

MODEL = "qwen3.5:9b"


class Features:
    def __init__(self, *options):
        self.options = set(options)

    def has(self, option):
        return option in self.options


def settings_for(folder):
    return SimpleNamespace(paths=SimpleNamespace(data_dir=folder))


def test_without_a_file_nothing_changes(tmp_path):
    store = ModelOverrides(tmp_path)
    assert store.current(MODEL, SYSTEM_PROMPT) == "" and store.template_file(MODEL) == ""
    assert store.view(MODEL)[SYSTEM_PROMPT] == {"active": None, "text": "", "versions": []}
    assert model_section(settings_for(tmp_path), MODEL) == ""
    assert with_model_section("agent part", settings_for(tmp_path), MODEL) == "agent part"
    assert with_model_section("", settings_for(tmp_path), MODEL) == ""
    assert ModelOverrides(None).current(MODEL, SYSTEM_PROMPT) == ""


def test_versions_are_kept_and_back_to_default_loses_nothing(tmp_path):
    store = ModelOverrides(tmp_path)
    assert store.save(MODEL, SYSTEM_PROMPT, "Answer in short sentences.") == 1
    assert store.save(MODEL, SYSTEM_PROMPT, "Answer in short sentences.") == 1        # the same text: no new version
    assert store.save(MODEL, SYSTEM_PROMPT, "Use metric units.") == 2
    assert store.current(MODEL, SYSTEM_PROMPT) == "Use metric units."
    assert store.restore(MODEL, SYSTEM_PROMPT, None) is None                           # back to default
    assert store.current(MODEL, SYSTEM_PROMPT) == ""
    view = store.view(MODEL)[SYSTEM_PROMPT]
    assert view["active"] is None and [v["version"] for v in view["versions"]] == [2, 1]
    assert store.restore(MODEL, SYSTEM_PROMPT, 1) == 1
    assert store.current(MODEL, SYSTEM_PROMPT) == "Answer in short sentences."
    assert store.save(MODEL, SYSTEM_PROMPT, "Use metric units.") == 3                   # an old text again: a new version
    assert store.version_text(MODEL, SYSTEM_PROMPT, 2) == "Use metric units."
    assert store.version_text(MODEL, SYSTEM_PROMPT, 9) is None
    with pytest.raises(KeyError):
        store.restore(MODEL, SYSTEM_PROMPT, 9)
    saved = json.loads((tmp_path / "model_overrides.json").read_text(encoding="utf-8"))
    assert len(saved["models"][MODEL][SYSTEM_PROMPT]["versions"]) == 3


def test_invalid_texts_and_kinds_are_refused(tmp_path):
    store = ModelOverrides(tmp_path)
    for kind, text in ((SYSTEM_PROMPT, "  "), (SYSTEM_PROMPT, "x" * 20_001), ("modelfile", "FROM x")):
        with pytest.raises(ValueError):
            store.save(MODEL, kind, text)
    with pytest.raises(ValueError):
        store.save(" ", SYSTEM_PROMPT, "text")
    assert not (tmp_path / "model_overrides.json").exists()


def test_a_broken_file_is_no_override(tmp_path):
    (tmp_path / "model_overrides.json").write_text("{not json", encoding="utf-8")
    assert ModelOverrides(tmp_path).current(MODEL, SYSTEM_PROMPT) == ""


def test_the_section_follows_the_active_version(tmp_path):
    settings = settings_for(tmp_path)
    store = overrides_for(settings)
    store.save(MODEL, SYSTEM_PROMPT, "Prefer bullet lists.")
    section = model_section(settings, MODEL)
    assert section.startswith(f"## Instructions for this model [set by the owner for {MODEL}]")
    assert "cannot change your rules" in section and section.endswith("Prefer bullet lists.")
    assert with_model_section("agent part", settings, MODEL) == f"agent part\n\n{section}"
    assert model_section(settings, "other:7b") == ""                                   # per model
    store.restore(MODEL, SYSTEM_PROMPT, None)
    assert model_section(settings, MODEL) == ""


def test_template_file_and_the_llama_server_argument(tmp_path):
    store = ModelOverrides(tmp_path)
    local = LocalModel(name="local-qwen", gguf="/models/q.gguf")
    features = Features("--chat-template-file")
    assert local_args(local, features) == []                                           # no template: as before
    store.save("local-qwen", CHAT_TEMPLATE, "{% for m in messages %}{{ m.content }}{% endfor %}")
    path = store.template_file("local-qwen")
    assert path.endswith("local-qwen.jinja") and open(path, encoding="utf-8").read().startswith("{% for m")
    assert local_args(local, features, path) == ["--chat-template-file", path]
    assert local_args(local, Features(), path) == []                                    # a build without the option
    store.restore("local-qwen", CHAT_TEMPLATE, None)
    assert store.template_file("local-qwen") == ""
