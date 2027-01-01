"""
UNS-13 (d) and (e): the model card's sampling of chat turns (engine/llm/catalogue/family_chat_sampling.py,
agent.family_sampling_chat: off by default) and what the model panel shows of a model (model_traits.py).

  - off (default): the options object comes back unchanged (the same object: the request is byte-identical);
  - on: only the keys nobody set are filled; a key of the profile or the Modelfile is never replaced; thinking turns
    of the hybrid Qwen models get the thinking row; a model without a row gets nothing;
  - traits: an ADAPTER line or a llama.cpp alias with its adapter = fine-tuned; the Modelfile's sampling; the
    RENDERER; a GGUF's file type as its quantisation.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine.llm.catalogue import family_chat_sampling as C
from engine.llm.catalogue import model_traits as T
from engine.llm.catalogue.model_registry import ModelInfo


def settings(mode="off"):
    return SimpleNamespace(agent=SimpleNamespace(family_sampling_chat=mode))


def model(name, family=None, **kwargs):
    return ModelInfo(name=name, capabilities=["tools"], prompt_family=family, **kwargs)


def test_off_by_default_returns_the_same_options(isolated_settings):
    assert isolated_settings.agent.family_sampling_chat == "off"
    options = {"temperature": 0.7}
    for name in ("qwen3.5:9b", "gemma3:12b", "mystery:7b"):
        assert C.fill(options, model(name), isolated_settings, think=False) is options
        assert C.fill(options, model(name), settings("off"), think=True) is options
    assert C.fill(options, model("gemma3:12b"), None, think=False) is options
    assert not C.chat_enabled(settings(False)) and C.chat_enabled(settings(True))


@pytest.mark.parametrize("name, think, expected", [
    ("qwen3.5:9b", True, {"temperature": 1.0, "top_p": 0.95, "top_k": 20, "min_p": 0.0, "presence_penalty": 1.5}),
    ("qwen3.5:9b", False, {"temperature": 0.7, "top_p": 0.8, "top_k": 20, "min_p": 0.0, "presence_penalty": 1.5}),
    ("qwen3:8b", True, {"temperature": 0.6, "top_p": 0.95, "top_k": 20, "min_p": 0.0}),
    ("qwen3:8b", False, {"temperature": 0.7, "top_p": 0.8, "top_k": 20, "min_p": 0.0}),
    ("qwen3-coder:30b", True, {"temperature": 0.7, "top_p": 0.8, "top_k": 20, "repeat_penalty": 1.05}),
    ("gemma3:12b", False, {"temperature": 1.0, "top_k": 64, "top_p": 0.95, "min_p": 0.0}),
    ("llama3.1:8b", True, {"temperature": 0.6, "top_p": 0.9}),
])
def test_on_fills_the_card_values(name, think, expected):
    assert C.fill({}, model(name), settings("on"), think=think) == expected


def test_on_never_replaces_what_the_profile_or_the_modelfile_set():
    own = {"temperature": 1.0, "top_k": 20, "top_p": 0.95, "presence_penalty": 1.5}
    filled = C.fill({"temperature": 0.3, "num_predict": 512}, model("qwen3.5:9b", sampling_defaults=own),
                    settings("on"), think=True)
    assert filled == {"temperature": 0.3, "num_predict": 512, "min_p": 0.0}
    untouched = {"temperature": 0.3}
    assert C.fill(untouched, model("mystery:7b"), settings("on"), think=False) is untouched
    full = {"temperature": 0.2, "top_p": 0.5}
    assert C.fill(full, model("llama3.1:8b"), settings("on"), think=False) is full


def test_on_with_llamacpp_serving_fills_the_modelfile_keys_too():
    # llama-server never reads the Ollama Modelfile: its keys are nobody's, so the card fills them (the profile's
    # keys still win); with Ollama serving, the Modelfile keeps them as before
    own = {"temperature": 1.0, "top_k": 20, "top_p": 0.95, "presence_penalty": 1.5}
    qwen = model("qwen3.5:9b", sampling_defaults=own)
    assert C.fill({}, qwen, settings("on"), think=False) == {"min_p": 0.0}
    assert C.fill({}, qwen, settings("on"), think=False, modelfile_applied=False) == {
        "temperature": 0.7, "top_p": 0.8, "top_k": 20, "min_p": 0.0, "presence_penalty": 1.5}
    assert C.fill({"temperature": 0.2}, qwen, settings("on"), think=True, modelfile_applied=False)["temperature"] == 0.2
    untouched = {}
    assert C.fill(untouched, qwen, settings("off"), think=False, modelfile_applied=False) is untouched


def test_the_panel_view_shows_both_modes_and_the_kept_keys():
    view = C.panel_view(model("qwen3:8b", sampling_defaults={"top_k": 20}), settings("off"))
    assert view["enabled"] is False and view["family"] == "qwen" and view["model_own"] == {"top_k": 20}
    assert view["thinking"]["temperature"] == 0.6 and view["non_thinking"]["temperature"] == 0.7
    assert "thinking mode" in view["thinking_source"]
    assert C.panel_view(model("mystery:7b"), settings("on"))["thinking"] == {}


def test_traits_from_the_modelfile_and_the_gguf_header():
    adapter = 'FROM qwen3:8b\nADAPTER /runs/r1/adapter.gguf\nPARAMETER temperature 0.6\n'
    assert T.fine_tuned_of_modelfile(adapter) == "adapter"
    assert T.fine_tuned_of_modelfile("FROM qwen3:8b\n# ADAPTER commented\n") is None
    assert T.fine_tuned_of_modelfile(None) is None
    assert T.renderer_of_modelfile("FROM x\nTEMPLATE {{ .Prompt }}\nRENDERER qwen3.5\nPARSER qwen3.5\n") == "qwen3.5"
    assert T.renderer_of_modelfile("FROM x\n") == ""
    params = 'presence_penalty               1.5\ntemperature                    1\ntop_k  20\nstop "<|im_end|>"\nnum_ctx 4096'
    assert T.sampling_of_parameters(params) == {"presence_penalty": 1.5, "temperature": 1, "top_k": 20}
    assert T.sampling_of_parameters(None) == {}
    assert T.quantization_of_gguf({"general.file_type": 15}) == "Q4_K_M"
    assert T.quantization_of_gguf({"general.file_type": 99}) == "type 99"
    assert T.quantization_of_gguf({}) is None and T.quantization_of_gguf({"general.file_type": True}) is None


def test_the_model_list_carries_the_new_fields():
    data = ModelInfo(name="m", quantization="Q4_K_M", fine_tuned="adapter", sampling_defaults={"top_k": 20}).to_dict()
    assert data["fine_tuned"] == "adapter" and data["quantization"] == "Q4_K_M" and data["sampling_defaults"] == {"top_k": 20}
    assert ModelInfo(name="m").to_dict()["fine_tuned"] is None
