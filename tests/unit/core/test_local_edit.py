"""
UNS-17: values written into settings.local.yaml as text (engine/core/settings/local_edit.py): only the changed lines
move, the owner's comments stay, quoted keys and flow mappings are understood, a shape it cannot edit safely is refused
with the file untouched, and the old file is kept first. Every test works on a temporary file.
"""

from __future__ import annotations

import os

import pytest
import yaml

from engine.core.settings.local_edit import edited_text, remove_local_values, removed_text, write_local_values

LOCAL = """# the owner's machine
server:
  lan_access: true            # from the phone too

llamacpp:
  binary: ~/llama/llama-server
  models: []                  # nothing on Ollama
  local_models:               # 2026-11-22: the big model
    "big:27b":
      gguf: ~/models/big.gguf
      adapters:               # order = adapter id
        a: ~/models/a.gguf
        b: ~/models/b.gguf
      default_adapter: a
      draft: {type: draft-mtp, path: ~/models/mtp.gguf}
      n_gpu_layers: auto      # planned
      context: 65536

society:
  local_area: somewhere
"""


def changed_lines(old: str, new: str) -> list[str]:
    before = old.splitlines()
    return [line for line in new.splitlines() if line not in before]


def test_only_the_changed_lines_move_and_comments_stay():
    new = edited_text(LOCAL, [(("llamacpp", "local_models", "big:27b", "n_gpu_layers"), 40),
                              (("llamacpp", "local_models", "big:27b", "draft", "type"), "none"),
                              (("llamacpp", "local_models", "big:27b", "default_adapter"), "b"),
                              (("llamacpp", "mlock"), True), (("llamacpp", "cache_ram_mb"), 4096)])
    assert changed_lines(LOCAL, new) == [
        "      default_adapter: b", "      draft: {type: none, path: ~/models/mtp.gguf}",
        "      n_gpu_layers: 40      # planned", "  mlock: true", "  cache_ram_mb: 4096"]
    assert len(new.splitlines()) == len(LOCAL.splitlines()) + 2
    for comment in ("# the owner's machine", "# from the phone too", "# nothing on Ollama", "# order = adapter id",
                    "# 2026-11-22: the big model"):
        assert comment in new
    parsed = yaml.safe_load(new)
    assert parsed["society"] == {"local_area": "somewhere"} and parsed["server"] == {"lan_access": True}
    assert parsed["llamacpp"]["mlock"] is True and parsed["llamacpp"]["local_models"]["big:27b"]["n_gpu_layers"] == 40


def test_a_new_key_section_and_file():
    new = edited_text(LOCAL, [(("llamacpp", "local_models", "big:27b", "mmproj"), "~/models/mmproj.gguf"),
                              (("personality", "x"), False)])
    assert yaml.safe_load(new)["llamacpp"]["local_models"]["big:27b"]["mmproj"] == "~/models/mmproj.gguf"
    assert new.endswith("\npersonality:\n  x: false\n")
    assert yaml.safe_load(edited_text("", [(("llamacpp", "mmap"), "off")])) == {"llamacpp": {"mmap": "off"}}
    flow = edited_text("llamacpp: {}   # empty\n", [(("llamacpp", "mlock"), True)])
    assert flow == "llamacpp: {mlock: true}   # empty\n"
    comments = edited_text("# empty: settings.yaml beside it is already merged\n", [(("llamacpp", "mmap"), "on")])
    assert comments.startswith("# empty:") and yaml.safe_load(comments) == {"llamacpp": {"mmap": "on"}}
    with pytest.raises(ValueError):
        edited_text("llamacpp: [\n", [(("llamacpp", "mlock"), True)])                # broken YAML: never "empty"


def test_shapes_it_cannot_edit_safely_are_refused():
    with pytest.raises(ValueError):
        edited_text("- a list\n", [(("llamacpp", "mlock"), True)])
    with pytest.raises(ValueError):
        edited_text("llamacpp: 3\n", [(("llamacpp", "mlock"), True)])
    anchors = "base: &b {mlock: false}\nllamacpp: *b\n"
    with pytest.raises(ValueError):
        edited_text(anchors, [(("llamacpp", "mlock"), True)])


def test_the_write_keeps_a_backup_with_the_file_permissions_first(tmp_path):
    path, backups = tmp_path / "settings.local.yaml", tmp_path / "data" / "settings_backups"
    path.write_text(LOCAL, encoding="utf-8")
    os.chmod(path, 0o600)
    backup = write_local_values([(("llamacpp", "mlock"), True)], path, backups, "llamacpp-switches")
    assert backup.parent == backups and backup.name.startswith("settings.local.yaml.")
    assert backup.name.endswith(".before-llamacpp-switches") and backup.read_text(encoding="utf-8") == LOCAL
    assert os.stat(backup).st_mode & 0o777 == 0o600 and os.stat(path).st_mode & 0o777 == 0o600
    assert yaml.safe_load(path.read_text(encoding="utf-8"))["llamacpp"]["mlock"] is True
    assert write_local_values([(("llamacpp", "mlock"), True)], path, backups, "x") is None   # nothing changed
    assert len(list(backups.iterdir())) == 1
    broken = tmp_path / "broken.yaml"
    broken.write_text("- a\n", encoding="utf-8")
    with pytest.raises(ValueError):
        write_local_values([(("llamacpp", "mlock"), True)], broken, backups, "x")
    assert broken.read_text(encoding="utf-8") == "- a\n" and len(list(backups.iterdir())) == 1


def test_a_key_is_removed_with_the_mapping_it_leaves_empty_and_nothing_else(tmp_path):
    """EV-10: the Setup check's reset takes its values out, so settings.yaml's defaults apply again."""
    text = LOCAL + "router:\n  fast_model: gemma3:12b   # mine\n  agent_model: qwen2.5-coder:7b\nollama:\n  keep_alive: 5m\n"
    without = removed_text(text, ["router", "agent_model"])
    assert yaml.safe_load(without)["router"] == {"fast_model": "gemma3:12b"} and "# mine" in without
    emptied = removed_text(without, ["ollama", "keep_alive"])
    assert "ollama" not in yaml.safe_load(emptied) and emptied.startswith(LOCAL)
    assert removed_text(text, ["router", "missing"]) == text
    with pytest.raises(ValueError):
        removed_text("router: {fast_model: a, agent_model: b}\n", ["router", "agent_model"])
    path = tmp_path / "settings.local.yaml"
    path.write_text(text, encoding="utf-8")
    backup = remove_local_values([["router", "agent_model"], ["ollama", "keep_alive"]], path, tmp_path / "b", "test")
    assert backup is not None and backup.read_text(encoding="utf-8") == text
    assert yaml.safe_load(path.read_text(encoding="utf-8"))["router"] == {"fast_model": "gemma3:12b"}
    assert remove_local_values([["router", "agent_model"]], path, tmp_path / "b", "test") is None
