"""
The cache cleanup's catalog (engine/maintenance/cache_cleanup/catalog.py) follows the backup manifest: every
"exclude" store is either offered or named in NEVER_OFFERED with a reason, never both; what is offered is an exclude
store (or the training store's regenerable parts); the users' files, the backups, the Trash, the models and the coding
work areas are never offered; the Hugging Face models are shown only.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from engine.core import accounts_folder
from engine.maintenance import backup_manifest
from engine.maintenance.cache_cleanup import catalog


def _settings(tmp_path):
    return SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path / "data", models_dir=tmp_path / "models"),
                           comfyui=SimpleNamespace(root_dir=tmp_path / "comfy"))


def test_every_exclude_store_is_offered_or_refused_with_a_reason():
    offered = {item.store for item in catalog.ITEMS if item.store and item.store != "training"}
    excludes = catalog.manifest_excludes()
    assert offered <= excludes                                   # only what the manifest calls regenerable
    assert not offered & set(catalog.NEVER_OFFERED)
    assert excludes - offered == set(catalog.NEVER_OFFERED), "classify the new store in catalog.py"
    assert all(reason.strip() for reason in catalog.NEVER_OFFERED.values())


def test_the_training_item_frees_only_what_the_manifest_calls_regenerable():
    store = backup_manifest.BY_NAME["training"]
    assert store.policy == backup_manifest.INCLUDE and catalog.training_skips() == (store.skip_any, store.skip_suffixes)
    assert set(store.skip_any) == {"checkpoints", "merged", "gguf"}


def test_user_data_and_models_are_never_offered():
    stores = {item.store for item in catalog.ITEMS}
    for never in ("files", "workspace", "recordings", "backups", "trash", "models", "deletion_snapshots", "worktrees",
                  "TEMPORARY_CHAT", backup_manifest.DATABASE_NAME, "memory", "personality", "accounts",
                  accounts_folder.LEGACY_NAME):
        assert never not in stores
    assert catalog.BY_ID["hf:hub"].mode == catalog.INFO and catalog.BY_ID["hf:hub"].group == catalog.PROTECTED
    assert len(catalog.BY_ID) == len(catalog.ITEMS)
    assert {item.group for item in catalog.ITEMS} <= set(catalog.GROUPS)
    assert all(item.chosen == (item.group == catalog.CACHES) for item in catalog.ITEMS)


def test_places_follow_the_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("HF_HOME", str(tmp_path / "hf"))
    monkeypatch.delenv("HF_HUB_CACHE", raising=False)
    monkeypatch.delenv("HF_XET_CACHE", raising=False)
    places = {place.item.id: place for place in catalog.places(_settings(tmp_path))}
    assert places["data:cache"].root == tmp_path / "data" / "cache"
    assert places["comfyui:output"].root == tmp_path / "comfy" / "output"
    assert places["hf:xet"].root == tmp_path / "hf" / "xet" and places["hf:hub"].protected
    assert catalog.place_of("data:nope", _settings(tmp_path)) is None
    roots = catalog.protected_roots(_settings(tmp_path))
    assert (tmp_path / "models").resolve() in roots and Path(catalog.MODELS_FOLDER).expanduser().resolve() in roots
