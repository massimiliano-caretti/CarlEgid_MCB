"""Offline version detection of the dependencies a coding turn uses (TODO I220 P1 f, engine/coding/knowledge/versions.py)."""

from __future__ import annotations

import json
import os
import time

from engine.coding.knowledge import versions
from engine.coding.knowledge.versions import environment_fingerprint, resolve_version, versioned_doc_url


def _dist(site, name, version, top=None, record=None):
    folder = site / f"{name}-{version}.dist-info"
    folder.mkdir(parents=True)
    (folder / "METADATA").write_text(f"Name: {name}\nVersion: {version}\n")
    if top:
        (folder / "top_level.txt").write_text(top + "\n")
    if record:
        (folder / "RECORD").write_text(record)
    return folder


def _touch_later(path):
    later = time.time() + 5
    os.utime(path, (later, later))


def test_python_installed_version_from_the_project_venv_by_import_name(tmp_path):
    site = tmp_path / ".venv" / "lib" / "python3.12" / "site-packages"
    _dist(site, "PyYAML", "6.0.1", top="yaml")
    _dist(site, "scikit_learn", "1.5.0", record="sklearn/__init__.py,,\nscikit_learn-1.5.0.dist-info/METADATA,,\n")
    (site / "yaml").mkdir()
    found = resolve_version(tmp_path, "yaml", "python")
    assert (found.version, found.source, found.distribution) == ("6.0.1", "installed", "PyYAML")
    assert found.location.endswith("yaml")
    assert resolve_version(tmp_path, "sklearn", "python").version == "1.5.0"


def test_python_installed_and_locked_versions_are_both_kept(tmp_path):
    site = tmp_path / ".venv" / "lib" / "python3.12" / "site-packages"
    _dist(site, "pandas", "2.2.1")
    (tmp_path / "uv.lock").write_text('[[package]]\nname = "pandas"\nversion = "2.1.0"\n')
    found = resolve_version(tmp_path, "pandas", "python")
    assert (found.version, found.locked, found.lockfile) == ("2.2.1", "2.1.0", "uv.lock")
    assert "uv.lock pins 2.1.0" in found.label()


def test_python_lockfile_requirement_pin_and_manifest_without_install(tmp_path):
    (tmp_path / "requirements.txt").write_text("requests==2.31.0\nhttpx>=0.27\n")
    pinned = resolve_version(tmp_path, "requests", "python")
    assert (pinned.version, pinned.source, pinned.lockfile) == ("2.31.0", "lockfile", "requirements.txt")
    assert "NOT installed" in pinned.label()
    ranged = resolve_version(tmp_path, "httpx", "python")
    assert (ranged.source, ranged.constraint, ranged.version) == ("manifest", "httpx>=0.27", "")
    assert resolve_version(tmp_path, "absent", "python").source == "unknown"


def test_js_node_modules_then_lockfiles(tmp_path):
    (tmp_path / "package.json").write_text(json.dumps({"dependencies": {"lodash": "^4.17.0", "zod": "^3"}}))
    (tmp_path / "node_modules" / "lodash").mkdir(parents=True)
    (tmp_path / "node_modules" / "lodash" / "package.json").write_text(json.dumps({"version": "4.17.21"}))
    (tmp_path / "package-lock.json").write_text(json.dumps({"packages": {"node_modules/lodash": {"version": "4.17.21"},
                                                                         "node_modules/zod": {"version": "3.23.8"}}}))
    lodash = resolve_version(tmp_path, "lodash", "js")
    assert (lodash.version, lodash.source, lodash.locked) == ("4.17.21", "installed", "4.17.21")
    zod = resolve_version(tmp_path, "zod", "js")
    assert (zod.version, zod.source, zod.constraint) == ("3.23.8", "lockfile", "^3")


def test_js_pnpm_and_yarn_locks(tmp_path):
    (tmp_path / "pnpm-lock.yaml").write_text("packages:\n  /react@18.3.1:\n    resolution: {}\n")
    assert resolve_version(tmp_path, "react", "js").version == "18.3.1"
    other = tmp_path / "y"
    other.mkdir()
    (other / "yarn.lock").write_text('"left-pad@^1.0.0":\n  version "1.3.0"\n')
    assert resolve_version(other, "left-pad", "js").version == "1.3.0"


def test_rust_cargo_lock_and_go_mod(tmp_path):
    (tmp_path / "Cargo.toml").write_text('[dependencies]\nserde-json = "1"\n')
    (tmp_path / "Cargo.lock").write_text('[[package]]\nname = "serde-json"\nversion = "1.0.120"\n')
    rust = resolve_version(tmp_path, "serde_json", "rust")
    assert (rust.version, rust.lockfile, rust.constraint) == ("1.0.120", "Cargo.lock", "1")
    (tmp_path / "go.mod").write_text("module x\n\ngo 1.22\n\nrequire (\n\tgithub.com/spf13/cobra v1.8.0\n)\n")
    go = resolve_version(tmp_path, "github.com/spf13/cobra/doc", "go")
    assert (go.version, go.lockfile) == ("v1.8.0", "go.mod")
    assert "no go.sum" in go.notes[0]


def test_versioned_doc_urls_name_the_version():
    assert versioned_doc_url("python", "yaml", "6.0.1", "PyYAML") == "https://pypi.org/project/PyYAML/6.0.1/"
    assert versioned_doc_url("js", "lodash", "4.17.21").endswith("/lodash/v/4.17.21")
    assert versioned_doc_url("rust", "serde_json", "1.0.1") == "https://docs.rs/serde-json/1.0.1"
    assert versioned_doc_url("go", "github.com/a/b", "v1.0.0") == "https://pkg.go.dev/github.com/a/b@v1.0.0"
    assert versioned_doc_url("python", "x", "") == ""


def test_fingerprint_changes_with_lockfile_and_installed_packages(tmp_path):
    site = tmp_path / ".venv" / "lib" / "python3.12" / "site-packages"
    _dist(site, "pandas", "2.2.1")
    first = environment_fingerprint(tmp_path)
    assert environment_fingerprint(tmp_path) == first
    (tmp_path / "uv.lock").write_text("")
    second = environment_fingerprint(tmp_path)
    assert second != first
    _dist(site, "numpy", "2.0.0")
    _touch_later(site)
    assert environment_fingerprint(tmp_path) != second


def test_site_index_is_rebuilt_after_an_install(tmp_path):
    site = tmp_path / ".venv" / "lib" / "python3.12" / "site-packages"
    _dist(site, "pandas", "2.2.1")
    assert resolve_version(tmp_path, "numpy", "python").source == "unknown"
    _dist(site, "numpy", "2.0.0")
    _touch_later(site)
    assert resolve_version(tmp_path, "numpy", "python").version == "2.0.0"
    assert (str(site), False) in versions._site_index
