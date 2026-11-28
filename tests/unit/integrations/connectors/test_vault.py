"""The Obsidian connector (engine/integrations/connectors/vault.py): notes of a vault folder, never outside it."""

from __future__ import annotations

import asyncio

import pytest

from engine.integrations.connectors import catalog
from engine.integrations.connectors.config import ServiceConfig
from engine.integrations.connectors.spec import ConnectorError
from engine.integrations.connectors.vault import VaultRunner


@pytest.fixture
def vault(tmp_path):
    root = tmp_path / "vault"
    (root / "Projects").mkdir(parents=True)
    (root / ".obsidian").mkdir()
    (root / ".obsidian" / "app.json").write_text("{}")
    (root / "Index.md").write_text("# Index\nSee [[CarlEgid plan|the plan]] and [[Ideas]].\n")
    (root / "Projects" / "CarlEgid plan.md").write_text("Connectors first.\nThen the voice.\n")
    (root / "Ideas.md").write_text("A vault search for connectors.\n")
    (tmp_path / "secret.md").write_text("outside")
    return VaultRunner(catalog.get("obsidian"), ServiceConfig(name="obsidian", enabled=True,
                                                              options={"vault": str(root)}))


def call(runner, operation, **arguments):
    return asyncio.run(runner.call(runner.spec.operation(operation), arguments))


def test_lists_searches_reads_and_finds_backlinks(vault):
    assert call(vault, "notes")["notes"] == ["Ideas.md", "Index.md", "Projects/CarlEgid plan.md"]
    found = call(vault, "search", text="connectors")["matches"]
    assert {item["path"] for item in found} == {"Ideas.md", "Projects/CarlEgid plan.md"}
    assert call(vault, "read", path="Projects/CarlEgid plan.md")["content"].startswith("Connectors first.")
    assert call(vault, "backlinks", name="CarlEgid plan")["matches"] == [{"path": "Index.md"}]


@pytest.mark.parametrize("path", ["../secret.md", "/../secret.md", ".obsidian/app.json"])
def test_paths_stay_inside_the_vault(vault, path):
    with pytest.raises(ConnectorError):
        call(vault, "read", path=path)


def test_writes_never_replace_a_note_unless_asked(vault):
    assert call(vault, "write", path="Inbox/New", content="hello") == {"written": "Inbox/New.md"}
    with pytest.raises(ConnectorError, match="exists"):
        call(vault, "write", path="Ideas.md", content="x")
    call(vault, "write", path="Ideas.md", content="replaced", overwrite=True)
    assert call(vault, "read", path="Ideas.md")["content"] == "replaced"


def test_a_vault_must_be_configured(tmp_path):
    runner = VaultRunner(catalog.get("obsidian"), ServiceConfig(name="obsidian", enabled=True))
    with pytest.raises(ConnectorError, match="no vault"):
        call(runner, "notes")
