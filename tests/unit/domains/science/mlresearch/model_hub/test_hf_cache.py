"""
Item 25: the models already in the Hugging Face hub cache, read where they are. The cache folder follows
huggingface_hub's order (HF_HUB_CACHE, HF_HOME/hub, ~/.cache/huggingface/hub); one snapshot per model repository
(refs/main first, else the newest); the size counts each blob once through the snapshot's links; an incomplete
download is flagged and never offered; dataset repositories are not models; nothing in the cache changes; a repository
is read again only when its folders change; the Training page and the Model Hub list the same complete models,
labelled by origin; the setting switches the cache off; and a cached snapshot taken for training still goes through
the model file scan, which follows the links into blobs/ and refuses a pickle that would run code.
"""

from __future__ import annotations

import collections
import hashlib
import json
import os
import pickle
import struct
import zipfile
from pathlib import Path

import pytest

from engine.domains.science.mlresearch.model_hub import hf_cache, local_models
from engine.domains.science.mlresearch.training import page_catalog

MAIN, OLD, OTHER = "a" * 40, "b" * 40, "c" * 40


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    for name in ("HF_HUB_CACHE", "HF_HOME"):
        monkeypatch.delenv(name, raising=False)
    hf_cache.forget()
    yield
    hf_cache.forget()


def _safetensors(size: int = 8) -> bytes:
    header = json.dumps({"w": {"dtype": "F16", "shape": [size // 2], "data_offsets": [0, size]}}).encode()
    return struct.pack("<Q", len(header)) + header + b"\0" * size


def _blob(repo: Path, data: bytes) -> str:
    digest = hashlib.sha256(data).hexdigest()
    (repo / "blobs").mkdir(parents=True, exist_ok=True)
    (repo / "blobs" / digest).write_bytes(data)
    return digest


def _snapshot(repo: Path, commit: str, files: dict[str, bytes]) -> Path:
    """The cache's layout: each file a relative link to ../../blobs/<hash> (deeper for a subfolder)."""
    folder = repo / "snapshots" / commit
    for name, data in files.items():
        link = folder / name
        link.parent.mkdir(parents=True, exist_ok=True)
        up = "../" * (name.count("/") + 2)
        os.symlink(f"{up}blobs/{_blob(repo, data)}", link)
    return folder


def _cache(root: Path) -> Path:
    """A fake hub cache: a model with two snapshots (refs/main on one), an incomplete download, a dataset."""
    weights, config = _safetensors(1000), json.dumps({"model_type": "qwen3"}).encode()
    repo = root / "models--Org--Tiny"
    _snapshot(repo, OLD, {"config.json": config, "model.safetensors": _safetensors(10)})
    _snapshot(repo, MAIN, {"config.json": config, "model.safetensors": weights, "tokenizer.json": b"{}",
                           "1_Pooling/config.json": b"{}", "copy/model.safetensors": weights})
    (repo / "refs").mkdir()
    (repo / "refs" / "main").write_text(MAIN)
    cut = root / "models--Org--Cut"
    _snapshot(cut, OTHER, {"config.json": config})
    (cut / "blobs" / ("d" * 64 + ".incomplete")).write_bytes(b"\0" * 50)
    _snapshot(root / "datasets--Org--Rows", MAIN, {"train.jsonl": b"{}\n"})
    return root


def _tree(root: Path) -> dict[str, tuple]:
    return {str(path.relative_to(root)): (path.is_symlink(), os.lstat(path).st_size, os.lstat(path).st_mtime_ns)
            for path in sorted(root.rglob("*"))}


def test_the_cache_folder_follows_huggingface_hubs_order(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert hf_cache.hub_root() == tmp_path / ".cache" / "huggingface" / "hub"
    assert hf_cache.hub_root({"HF_HOME": str(tmp_path / "hf")}) == tmp_path / "hf" / "hub"
    assert hf_cache.hub_root({"HF_HOME": "/x", "HF_HUB_CACHE": str(tmp_path / "c")}) == tmp_path / "c"


def test_one_snapshot_per_model_with_its_size_and_files_and_incomplete_ones_flagged(tmp_path):
    root = _cache(tmp_path / "hub")
    before = _tree(root)
    found = {entry["repo"]: entry for entry in hf_cache.entries(root)}
    assert sorted(found) == ["Org/Cut", "Org/Tiny"]                          # the dataset is not a model
    tiny = found["Org/Tiny"]
    assert tiny["commit"] == MAIN and tiny["ref"] == "main" and tiny["folder"] == str(root / "models--Org--Tiny" /
                                                                                       "snapshots" / MAIN)
    weights = len(_safetensors(1000))
    assert tiny["size_bytes"] == weights + len(b'{"model_type": "qwen3"}') + 2     # each blob once (the copies)
    assert (tiny["safetensors"], tiny["config"], tiny["tokenizer"], tiny["model_type"]) == (True, True, True, "qwen3")
    assert tiny["incomplete"] is False and tiny["offered"] is True and tiny["origin"] == "hf_cache"
    cut = found["Org/Cut"]
    assert cut["incomplete"] is True and cut["offered"] is False and cut["ref"] == ""
    assert _tree(root) == before                                             # nothing written, moved or deleted


def test_without_refs_main_the_newest_snapshot_is_taken_and_a_missing_blob_is_incomplete(tmp_path):
    repo = tmp_path / "hub" / "models--Org--Two"
    config = json.dumps({"model_type": "llama"}).encode()
    old = _snapshot(repo, OLD, {"config.json": config, "model.safetensors": _safetensors()})
    new = _snapshot(repo, MAIN, {"config.json": config, "model.safetensors": _safetensors(16)})
    os.utime(old, ns=(1, 1))
    os.utime(new, ns=(2, 2))
    entry = hf_cache.entries(tmp_path / "hub")[0]
    assert entry["commit"] == MAIN and entry["ref"] == "" and entry["offered"]
    for blob in (repo / "blobs").iterdir():
        if len(blob.read_bytes()) > 40:
            blob.unlink()
    os.utime(repo / "blobs", ns=(3, 3))
    entry = hf_cache.entries(tmp_path / "hub")[0]
    assert entry["incomplete"] and entry["missing"] == ["model.safetensors"] and not entry["offered"]


def test_a_blob_that_is_itself_a_link_to_a_shared_store_is_followed_to_its_bytes(tmp_path):
    store = tmp_path / "store" / "66"
    store.mkdir(parents=True)
    (store / "weights").write_bytes(_safetensors(4000))
    repo = tmp_path / "hub" / "models--Org--Shared"
    _snapshot(repo, MAIN, {"config.json": b"{}"})
    (repo / "blobs" / "w").symlink_to(store / "weights")
    os.symlink("../../blobs/w", repo / "snapshots" / MAIN / "model.safetensors")
    entry = hf_cache.entries(tmp_path / "hub")[0]
    assert entry["size_bytes"] == len(_safetensors(4000)) + 2 and entry["offered"]


def test_a_repository_is_read_again_only_when_its_folders_change(tmp_path, monkeypatch):
    root = _cache(tmp_path / "hub")
    calls = []
    real = hf_cache.repo_entry
    monkeypatch.setattr(hf_cache, "repo_entry", lambda repo: calls.append(repo.name) or real(repo))
    hf_cache.entries(root)
    hf_cache.entries(root)
    assert sorted(calls) == ["models--Org--Cut", "models--Org--Tiny"]
    (root / "models--Org--Cut" / "blobs" / ("d" * 64 + ".incomplete")).rename(root / "models--Org--Cut" / "blobs" /
                                                                                ("d" * 64))
    calls.clear()
    assert [entry["incomplete"] for entry in hf_cache.entries(root)] == [False, False]
    assert calls == ["models--Org--Cut"]


def test_the_training_page_and_the_model_hub_list_the_same_complete_models(isolated_settings, tmp_path, monkeypatch):
    root = _cache(tmp_path / "hub")
    monkeypatch.setenv("HF_HUB_CACHE", str(root))
    monkeypatch.setattr(isolated_settings.paths, "models_dir", tmp_path / "models")
    (tmp_path / "models").mkdir()
    rows = page_catalog.models(isolated_settings)
    assert [(row["name"], row["origin"], row["commit"]) for row in rows] == [("Org/Tiny", "hf_cache", MAIN)]
    assert rows[0]["path"].endswith(MAIN) and rows[0]["model_type"] == "qwen3"
    listed = local_models.listing(isolated_settings)
    assert [(entry["name"], entry["origin"], entry["source"]["revision"]) for entry in listed["entries"]] == \
        [("Org/Tiny", "hf_cache", MAIN)]
    assert listed["entries"][0]["path"] == rows[0]["path"] and listed["entries"][0]["kinds"] == ["safetensors"]
    assert listed["hf_cache"]["root"] == str(root)
    assert [item["repo"] for item in listed["hf_cache"]["incomplete"]] == ["Org/Cut"]


def test_off_the_cache_is_not_read(isolated_settings, tmp_path, monkeypatch):
    monkeypatch.setenv("HF_HUB_CACHE", str(_cache(tmp_path / "hub")))
    monkeypatch.setattr(isolated_settings.paths, "models_dir", tmp_path / "models")
    monkeypatch.setattr(isolated_settings.mlresearch, "hf_cache_models", False)
    monkeypatch.setattr(hf_cache, "entries", lambda root=None: pytest.fail("the cache was read"))
    assert page_catalog.models(isolated_settings) == []
    assert "hf_cache" not in local_models.listing(isolated_settings)
    assert tmp_path / "hub" not in page_catalog.model_roots(isolated_settings)


class _Payload:
    def __reduce__(self):
        return (os.system, ("true",))


def _torch_zip(payload: bytes, folder: Path) -> bytes:
    path = folder / "zip.tmp"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("archive/data.pkl", payload)
        archive.writestr("archive/version", "3")
    data = path.read_bytes()
    path.unlink()
    return data


def test_a_cached_snapshot_taken_for_training_goes_through_the_model_file_scan(services, tmp_path, monkeypatch):
    from engine.domains.science.mlresearch.tools import lora
    from tests.unit.domains.science.mlresearch.test_ml_train_lora import run
    from tests.unit.domains.science.mlresearch.test_mlresearch_agent import _context

    root = _cache(tmp_path / "hub")
    monkeypatch.setenv("HF_HUB_CACHE", str(root))
    evil = pickle.dumps({"state": collections.OrderedDict(w=1), "x": _Payload()}, protocol=4)
    folder = _snapshot(root / "models--Org--Tiny", MAIN, {"pytorch_model.bin": _torch_zip(evil, tmp_path)})
    hf_cache.forget()
    row = next(row for row in page_catalog.models(services.settings) if row["name"] == "Org/Tiny")
    assert row["path"] == str(folder)
    scanned = []
    real = lora._scanned
    monkeypatch.setattr(lora, "_scanned", lambda base, settings: scanned.append(str(base)) or real(base, settings))
    monkeypatch.setattr("engine.domains.science.mlresearch.load_train_lora",
                        lambda: pytest.fail("the model was loaded before its scan"))
    data = tmp_path / "rows"
    data.mkdir()
    (data / "train.jsonl").write_text("{}\n")
    context, _ = _context(services, project_root=tmp_path)
    result = run({"operation": "plan", "args": {"base_model": row["path"], "data": str(data)}}, context)
    assert scanned == [row["path"]]
    assert not result.ok and "pytorch_model.bin would run code" in result.output
