"""
engine/llm/catalogue/gguf_import.py and the models-folder scan of model_registry (live 2026-11-24, two failed imports):
a vision projector, a LoRA adapter or a draft is no importable model; a folder whose model Ollama already has is not
offered again; the Modelfile names the projector and, for a known family, Ollama's renderer and parser.
"""

from __future__ import annotations

import asyncio

from engine.llm.catalogue import gguf_import as G
from engine.llm.catalogue.model_registry import ModelRegistry
from tests.support.gguf_files import lora, model, projector, write_gguf


class Ollama:
    def __init__(self, names=()):
        self.names = list(names)

    async def list_models(self):
        return [{"name": name, "details": {}} for name in self.names]

    async def show_model(self, name):
        return {"capabilities": ["completion"], "model_info": {}}


def importable(tmp_path, names=()) -> dict:
    registry = ModelRegistry(Ollama(names), tmp_path)
    return {info.name: info.gguf_path for info in asyncio.run(registry.refresh()) if info.source == "importable"}


# --------------------------------------------------------------------------- #
# Which GGUF is a model
# --------------------------------------------------------------------------- #

def test_projector_adapter_and_draft_are_not_models(tmp_path):
    main = model(tmp_path / "Q" / "Q-9B-Q4_K_M.gguf", name="Qwen3.5 9B")
    assert G.is_model(main)
    assert not G.is_model(projector(tmp_path / "Q" / "mmproj-Q-BF16.gguf"))
    assert not G.is_model(projector(tmp_path / "Q" / "vision.gguf"))               # by its header alone
    assert not G.is_model(write_gguf(tmp_path / "Q" / "q.mmproj.gguf"))            # by its name alone
    assert not G.is_model(lora(tmp_path / "Q" / "extra.gguf"))
    assert not G.is_model(model(tmp_path / "Q" / "dflash-Q-Q4_0.gguf", arch="dflash"))
    assert not G.is_model(model(tmp_path / "Q" / "mtp-Q-Q4_0.gguf"))
    assert not G.is_model(model(tmp_path / "W" / "Wan2.2-TI2V-5B-Q8_0.gguf"))
    broken = tmp_path / "B" / "b.gguf"
    broken.parent.mkdir()
    broken.write_bytes(b"GGUF")                                                    # unreadable header: judged by name
    assert G.is_model(broken)


def test_the_scan_offers_the_model_once_and_never_its_projector(tmp_path):
    main = model(tmp_path / "Vision_Model" / "vision-Q4.gguf", name="Qwen3.5 9B")
    projector(tmp_path / "Vision_Model" / "mmproj-vision-F16.gguf")
    lora(tmp_path / "Vision_Model" / "vision-lora-F16.gguf")
    assert importable(tmp_path) == {"vision_model:local": str(main)}
    assert G.projector_for(main) == tmp_path / "Vision_Model" / "mmproj-vision-F16.gguf"


def test_two_quantisations_in_one_folder_get_their_own_names(tmp_path):
    model(tmp_path / "Pair" / "pair-Q4_K_M.gguf")
    model(tmp_path / "Pair" / "pair-Q8_0.gguf")
    assert set(importable(tmp_path)) == {"pair-q4_k_m:local", "pair-q8_0:local"}


def test_a_folder_whose_model_ollama_has_is_not_offered(tmp_path):
    model(tmp_path / "Tagged" / "t.gguf")
    (tmp_path / "Tagged" / ".ollama_model").write_text("tagged:9b\n")
    model(tmp_path / "Shown" / "s.gguf")
    (tmp_path / "Shown" / "Modelfile.txt").write_text("# To build a new Modelfile...\n# FROM shown:4b\n\nFROM /blobs/x\n")
    model(tmp_path / "Plain" / "p.gguf")
    (tmp_path / "Plain" / "Modelfile").write_text("FROM bge-m3\n")
    model(tmp_path / "Owner" / "o.gguf")
    (tmp_path / "Owner" / "Modelfile").write_text("FROM /home/me/Owner/o.gguf\n")      # a path, not a model name
    names = {"tagged:9b", "shown:4b", "bge-m3:latest"}
    assert set(importable(tmp_path, names)) == {"owner:local"}
    assert set(importable(tmp_path)) == {"tagged:local", "shown:local", "plain:local", "owner:local"}


# --------------------------------------------------------------------------- #
# The Modelfile
# --------------------------------------------------------------------------- #

def test_renderer_and_parser_only_for_families_known_with_certainty():
    assert G.ollama_renderer({"general.architecture": "qwen35", "general.basename": "Qwen3.5"}, "") == "qwen3.5"
    assert G.ollama_renderer({"general.architecture": "qwen35"}, "qwen3.5-4b qwen3.5-4b") == "qwen3.5"
    assert G.ollama_renderer({"general.architecture": "qwen35", "general.name": "Qwen3.8-27B"}, "") is None
    assert G.ollama_renderer({"general.architecture": "qwen3vl"}, "Qwen3-VL-8B-Thinking") == "qwen3-vl-thinking"
    assert G.ollama_renderer({"general.architecture": "qwen3vl"}, "Qwen3-VL-8B-Instruct") == "qwen3-vl-instruct"
    assert G.ollama_renderer({"general.architecture": "qwen3vl"}, "qwen3-vl-8b") is None
    assert G.ollama_renderer({"general.architecture": "qwen3moe"}, "Qwen3-Coder-30B-A3B") == "qwen3-coder"
    assert G.ollama_renderer({"general.architecture": "llama"}, "Llama-3.1-8B") is None
    assert G.ollama_renderer({}, "qwen3.5") is None


def test_modelfile_names_the_projector_and_the_family(tmp_path):
    main = model(tmp_path / "Q" / "Q-9B-Q4_K_M.gguf", name="Qwen3.5-9B-Uncensored")
    mmproj = projector(tmp_path / "Q" / "mmproj-Q-BF16.gguf")
    (tmp_path / "Q" / "model.yaml").write_text("generation_defaults: {temperature: 0.6, stop: ['<|im_end|>']}\n"
                                               "default_context: 32768\n")
    lines = G.build_modelfile(main, mmproj).splitlines()
    assert lines[0] == G.MODELFILE_MARK
    assert lines[1:5] == [f"FROM {main}", f"FROM {mmproj}", "RENDERER qwen3.5", "PARSER qwen3.5"]
    assert lines[5:] == ["PARAMETER temperature 0.6", 'PARAMETER stop "<|im_end|>"', "PARAMETER num_ctx 32768"]
    other = model(tmp_path / "L" / "llama.gguf", arch="llama")
    assert G.build_modelfile(other).splitlines() == [G.MODELFILE_MARK, f"FROM {other}"]
    (tmp_path / "L" / "model.yaml").write_text("renderer: cogito\nparser: cogito\n")
    assert G.build_modelfile(other).splitlines()[2:] == ["RENDERER cogito", "PARSER cogito"]


def test_an_owner_file_is_never_overwritten_or_removed(tmp_path):
    (tmp_path / G.MODELFILE_NAME).write_text("FROM mine\n")
    written = G.write_modelfile(tmp_path, G.MODELFILE_MARK + "\nFROM x\n")
    assert written.name == f"{G.MODELFILE_NAME}.1"
    G.remove_modelfile(written)
    G.remove_modelfile(tmp_path / G.MODELFILE_NAME)
    assert [path.name for path in tmp_path.iterdir()] == [G.MODELFILE_NAME]
    assert (tmp_path / G.MODELFILE_NAME).read_text() == "FROM mine\n"
