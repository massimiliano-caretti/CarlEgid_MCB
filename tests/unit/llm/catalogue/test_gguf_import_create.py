"""
ModelRegistry.import_gguf with a fake `ollama` CLI (no real create, nothing downloaded): the Modelfile is written next
to the GGUF, not in the system /tmp the snap CLI cannot see (live 2026-11-24: "no Modelfile or safetensors files
found"), it names the vision projector, and it is gone afterwards whether the create worked or not.
"""

from __future__ import annotations

import asyncio
import os
import stat

import pytest

from engine.llm.catalogue import model_registry
from engine.llm.catalogue.gguf_import import MODELFILE_NAME
from engine.llm.catalogue.model_registry import ModelRegistry
from tests.support.gguf_files import model, projector

FAKE_CLI = """#!/bin/sh
# fake `ollama create <name> -f <file>`, a snap CLI: it sees only files under the models folder (not the system /tmp)
case "$4" in "$FAKE_MODELS"/*) ;; *) echo "Error: no Modelfile or safetensors files found"; exit 1;; esac
cp "$4" "$(dirname "$0")/seen_modelfile" || exit 1
echo "$4" > "$(dirname "$0")/seen_path"
exit ${FAKE_EXIT:-0}
"""


class Ollama:
    def __init__(self):
        self.names: list[str] = []

    async def list_models(self):
        return [{"name": name, "details": {}} for name in self.names]

    async def show_model(self, name):
        return {"capabilities": ["completion", "vision"], "model_info": {}}


@pytest.fixture
def setup(tmp_path, monkeypatch):
    models, bin_dir = tmp_path / "models", tmp_path / "bin"
    bin_dir.mkdir()
    cli = bin_dir / "ollama"
    cli.write_text(FAKE_CLI)
    cli.chmod(cli.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setattr(model_registry.shutil, "which", lambda name: str(cli))
    monkeypatch.setenv("FAKE_MODELS", str(models))
    main = model(models / "Vision_9B" / "vision-9B-Q4_K_M.gguf", name="Qwen3.5 9B")
    mmproj = projector(models / "Vision_9B" / "mmproj-vision-9B-BF16.gguf")
    client = Ollama()
    return ModelRegistry(client, models), client, bin_dir, main, mmproj


def test_import_writes_the_modelfile_beside_the_gguf_and_removes_it(setup, monkeypatch):
    registry, client, bin_dir, main, mmproj = setup
    real_exec = asyncio.create_subprocess_exec

    async def exec_then_listed(*args, **kwargs):
        client.names.append("vision_9b:local")              # Ollama has it once the create returns
        return await real_exec(*args, **kwargs)

    monkeypatch.setattr(model_registry.asyncio, "create_subprocess_exec", exec_then_listed)
    info = asyncio.run(registry.import_gguf("vision_9b:local"))

    assert info.source == "ollama" and info.has_vision
    assert (bin_dir / "seen_path").read_text().strip() == str(main.parent / MODELFILE_NAME)
    seen = (bin_dir / "seen_modelfile").read_text().splitlines()
    assert seen[1:5] == [f"FROM {main}", f"FROM {mmproj}", "RENDERER qwen3.5", "PARSER qwen3.5"]
    assert sorted(path.name for path in main.parent.iterdir()) == [mmproj.name, main.name]   # no stray file


def test_a_failed_create_leaves_no_file_and_says_why(setup, monkeypatch):
    registry, _client, bin_dir, main, mmproj = setup
    monkeypatch.setenv("FAKE_EXIT", "1")
    with pytest.raises(RuntimeError, match="Import failed"):
        asyncio.run(registry.import_gguf("vision_9b:local"))
    assert (bin_dir / "seen_modelfile").exists()
    assert sorted(path.name for path in main.parent.iterdir()) == [mmproj.name, main.name]


def test_the_projector_is_never_offered_for_import(setup):
    registry = setup[0]
    with pytest.raises(ValueError):
        asyncio.run(registry.import_gguf("vision_9b-mmproj:local"))
    names = [info.name for info in asyncio.run(registry.refresh())]
    assert names == ["vision_9b:local"]


@pytest.mark.skipif(os.name != "posix", reason="a read-only folder is a POSIX permission")
def test_a_read_only_folder_gives_a_clear_error(setup):
    registry, _client, _bin, main, _mmproj = setup
    main.parent.chmod(0o555)
    try:
        if os.access(main.parent, os.W_OK):
            pytest.skip("running as a user who can write anywhere")
        with pytest.raises(RuntimeError, match="cannot write the Modelfile"):
            asyncio.run(registry.import_gguf("vision_9b:local"))
    finally:
        main.parent.chmod(0o755)
