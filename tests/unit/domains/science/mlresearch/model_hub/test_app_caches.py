"""
PCC-25: the ModelScope cache and LM Studio's models folder read in place, as the Hugging Face cache is (app_caches.py).
The folders follow each app's own order (MODELSCOPE_CACHE, else ~/.cache/modelscope/hub; LM Studio's settings, its
home pointer, ~/.lmstudio, the older ~/.cache/lm-studio, CarlEgid's own override first); one entry per model folder
in ModelScope's two layouts ("___" read as "."), sizes counted once per file, an unfinished download (ModelScope's temp
folder, a partial file) flagged and never offered, GGUF and MLX models listed but not offered for training; the
Training page and the Model Hub list them labelled by origin; each switch turns its folder off; nothing is changed.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from engine.domains.science.mlresearch.model_hub import app_caches, local_models
from engine.domains.science.mlresearch.training import page_catalog

CONFIG = json.dumps({"model_type": "qwen2"})


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    for name in ("MODELSCOPE_CACHE", "CARLEGID_LMSTUDIO_MODELS"):
        monkeypatch.delenv(name, raising=False)
    app_caches.forget()
    yield
    app_caches.forget()


def _model(folder: Path, files: dict[str, str | bytes]) -> Path:
    for name, data in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data.encode() if isinstance(data, str) else data)
    return folder


def _modelscope(root: Path) -> Path:
    """New layout (models/<org>/<name>, a hard link, a model still downloading) and the old one (<org>/<name>)."""
    tiny = _model(root / "models" / "Qwen" / "Qwen2___5-0___5B",
                  {"config.json": CONFIG, "model.safetensors": b"\0" * 1000, "tokenizer.json": "{}",
                   ".mdl": "meta", "configuration.json": "{}"})
    os.link(tiny / "model.safetensors", tiny / "same-bytes.safetensors")
    _model(root / "models" / "Org" / "Cut", {"config.json": CONFIG, "model.safetensors": b"\0" * 10})
    _model(root / "models" / "._____temp" / "Org" / "Cut", {"model-00002.safetensors": b"\0" * 5})
    _model(root / "Old" / "Bert", {"config.json": json.dumps({"model_type": "bert"}), "model.safetensors": b"\0"})
    _model(root / "Old" / "Notes", {"readme.md": "no model here"})
    return root


def _lmstudio(root: Path) -> Path:
    _model(root / "lmstudio-community" / "Qwen3-1.7B-GGUF", {"Qwen3-1.7B-Q4_K_M.gguf": b"\0" * 300})
    _model(root / "mlx-community" / "Qwen3-4bit", {"config.json": json.dumps({"model_type": "qwen3",
                                                                            "quantization": {"bits": 4}}),
                                                   "model.safetensors": b"\0" * 20})
    _model(root / "Org" / "Plain", {"config.json": CONFIG, "model.safetensors": b"\0" * 30})
    _model(root / "Org" / "Partial", {"big.gguf.part": b"\0" * 7, "big-Q8.gguf": b"\0" * 2})
    return root


def _tree(root: Path) -> dict[str, tuple]:
    return {str(path.relative_to(root)): (os.lstat(path).st_size, os.lstat(path).st_mtime_ns)
            for path in sorted(root.rglob("*"))}


def test_the_folders_follow_each_apps_order(tmp_path, monkeypatch):
    home = tmp_path / "home"
    assert app_caches.modelscope_root({}, home) == home / ".cache" / "modelscope" / "hub"
    assert app_caches.modelscope_root({"MODELSCOPE_CACHE": str(tmp_path / "ms")}, home) == tmp_path / "ms"
    assert app_caches.lmstudio_root({}, home) == home / ".lmstudio" / "models"          # nothing yet: the default
    (home / ".cache" / "lm-studio" / "models").mkdir(parents=True)
    assert app_caches.lmstudio_root({}, home) == home / ".cache" / "lm-studio" / "models"
    (home / ".lmstudio" / "models").mkdir(parents=True)
    assert app_caches.lmstudio_root({}, home) == home / ".lmstudio" / "models"
    moved = tmp_path / "elsewhere"
    (moved / "models").mkdir(parents=True)
    (home / ".lmstudio-home-pointer").write_text(f"{moved}\n")
    assert app_caches.lmstudio_root({}, home) == moved / "models"
    (tmp_path / "big-disk").mkdir()
    (moved / "settings.json").write_text(json.dumps({"downloadsFolder": str(tmp_path / "big-disk")}))
    assert app_caches.lmstudio_root({}, home) == tmp_path / "big-disk"
    (home / ".lmstudio-home-pointer").write_text(str(tmp_path / "gone"))                   # a stale pointer
    assert app_caches.lmstudio_root({}, home) == home / ".lmstudio" / "models"
    override = {"CARLEGID_LMSTUDIO_MODELS": str(tmp_path / "mine")}
    assert app_caches.lmstudio_root(override, home) == tmp_path / "mine"


def test_modelscope_one_entry_per_model_in_both_layouts(tmp_path):
    root = _modelscope(tmp_path / "hub")
    before = _tree(root)
    found = {entry["repo"]: entry for entry in app_caches.entries(app_caches.MODELSCOPE, root)}
    assert sorted(found) == ["Old/Bert", "Org/Cut", "Qwen/Qwen2.5-0.5B"]                # Old/Notes: no model
    tiny = found["Qwen/Qwen2.5-0.5B"]
    assert tiny["offered"] and tiny["tokenizer"] and tiny["model_type"] == "qwen2" and tiny["kinds"] == ["safetensors"]
    assert tiny["size_bytes"] == 1000 + 2 + 4 + 2 + len(CONFIG)                        # the hard link counted once
    assert tiny["origin"] == "modelscope_cache" and tiny["folder"].endswith("Qwen2___5-0___5B")
    assert found["Org/Cut"]["incomplete"] and not found["Org/Cut"]["offered"]          # still in ._____temp
    assert found["Old/Bert"]["offered"] and found["Old/Bert"]["model_type"] == "bert"
    assert _tree(root) == before                                                       # nothing changed


def test_lmstudio_models_gguf_and_mlx_listed_not_offered_and_partial_flagged(tmp_path):
    found = {entry["repo"]: entry for entry in app_caches.entries(app_caches.LMSTUDIO, _lmstudio(tmp_path / "m"))}
    gguf = found["lmstudio-community/Qwen3-1.7B-GGUF"]
    assert gguf["kinds"] == ["gguf"] and gguf["size_bytes"] == 300 and not gguf["offered"] and not gguf["incomplete"]
    assert not found["mlx-community/Qwen3-4bit"]["offered"]                            # MLX-quantised weights
    assert found["Org/Plain"]["offered"] and found["Org/Plain"]["origin"] == "lmstudio"
    assert found["Org/Partial"]["incomplete"] and found["Org/Partial"]["missing"] == ["big.gguf.part"]


def test_a_model_folder_is_read_again_only_when_it_changes(tmp_path, monkeypatch):
    root = _lmstudio(tmp_path / "m")
    app_caches.entries(app_caches.LMSTUDIO, root)
    calls = []
    real = app_caches.folder_entry
    monkeypatch.setattr(app_caches, "folder_entry", lambda *args: calls.append(args[1]) or real(*args))
    app_caches.entries(app_caches.LMSTUDIO, root)
    assert calls == []
    (root / "Org" / "Partial" / "big.gguf.part").rename(root / "Org" / "Partial" / "big.gguf")
    entry = next(e for e in app_caches.entries(app_caches.LMSTUDIO, root) if e["repo"] == "Org/Partial")
    assert calls == ["Org/Partial"] and not entry["incomplete"]


def test_the_training_page_and_the_model_hub_list_them_by_origin(isolated_settings, tmp_path, monkeypatch):
    monkeypatch.setenv("MODELSCOPE_CACHE", str(_modelscope(tmp_path / "ms")))
    monkeypatch.setenv("CARLEGID_LMSTUDIO_MODELS", str(_lmstudio(tmp_path / "lms")))
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "no-hub"))
    monkeypatch.setattr(isolated_settings.paths, "models_dir", tmp_path)       # the caches inside it: not walked
    rows = page_catalog.models(isolated_settings)
    assert [(row["name"], row["origin"]) for row in rows] == [
        ("Old/Bert", "modelscope_cache"), ("Org/Plain", "lmstudio"), ("Qwen/Qwen2.5-0.5B", "modelscope_cache")]
    listed = local_models.listing(isolated_settings)
    cached = {entry["name"]: entry for entry in listed["entries"] if entry.get("origin")}
    assert sorted(cached) == ["Old/Bert", "Org/Plain", "Qwen/Qwen2.5-0.5B", "lmstudio-community/Qwen3-1.7B-GGUF",
                              "mlx-community/Qwen3-4bit"]
    assert cached["lmstudio-community/Qwen3-1.7B-GGUF"]["source"]["from"] == "lm studio"
    assert cached["Qwen/Qwen2.5-0.5B"]["source"]["from"] == "modelscope cache"
    assert [item["repo"] for item in listed["modelscope_cache"]["incomplete"]] == ["Org/Cut"]
    assert [item["repo"] for item in listed["lmstudio"]["incomplete"]] == ["Org/Partial"]
    assert listed["lmstudio"]["root"] == str(tmp_path / "lms")


def test_each_switch_turns_its_folder_off(isolated_settings, tmp_path, monkeypatch):
    monkeypatch.setenv("MODELSCOPE_CACHE", str(_modelscope(tmp_path / "ms")))
    monkeypatch.setenv("CARLEGID_LMSTUDIO_MODELS", str(_lmstudio(tmp_path / "lms")))
    monkeypatch.setattr(isolated_settings.paths, "models_dir", tmp_path / "models")
    monkeypatch.setattr(isolated_settings.mlresearch, "hf_cache_models", False)
    monkeypatch.setattr(isolated_settings.mlresearch, "modelscope_cache_models", False)
    listed = local_models.listing(isolated_settings)
    assert "modelscope_cache" not in listed and "lmstudio" in listed
    monkeypatch.setattr(isolated_settings.mlresearch, "lmstudio_models", False)
    monkeypatch.setattr(app_caches, "entries", lambda *args: pytest.fail("a cache was read"))
    assert page_catalog.models(isolated_settings) == [] and "lmstudio" not in local_models.listing(isolated_settings)
