"""
The accounts' folder in the backups (engine/maintenance/backup_manifest.py "accounts", RENAMED; engine/core/
accounts_folder.py): archived once, as accounts/, whether the old name Synthetic_Person is the link the rename left
(never archived a second time, never "unclassified") or still the real folder (a filesystem with no links); an archive
of the previous version, which holds Synthetic_Person/, restores into accounts/. Temporary data folders only.
"""

from __future__ import annotations

import json
import shutil
import zipfile
from pathlib import Path

from engine.core import accounts_folder
from engine.maintenance import backup_manifest as rules

ACCOUNT = "sam_u1abcdef"
VOICE = f"{ACCOUNT}/media/voices/u1/mine.wav"


def _old_layout(data: Path) -> None:
    voice = data / accounts_folder.LEGACY_NAME / VOICE
    voice.parent.mkdir(parents=True)
    voice.write_bytes(b"RIFF-voice")


def _members(services, name: str) -> tuple[list[str], dict]:
    with zipfile.ZipFile(services.backups.backup_dir / name) as archive:
        return archive.namelist(), json.loads(archive.read(rules.MANIFEST_NAME))


def test_the_renamed_folder_is_archived_once_and_the_link_is_not_unclassified(services):
    data = Path(services.settings.paths.data_dir)
    _old_layout(data)
    assert accounts_folder.migrate(data) == accounts_folder.MOVED
    made = services.backups.create_backup()
    members, manifest = _members(services, made["name"])
    assert members.count(f"accounts/{VOICE}") == 1
    assert not any(member.startswith(accounts_folder.LEGACY_NAME) for member in members)
    assert [entry["name"] for entry in manifest["stores"]].count("accounts") == 1
    assert accounts_folder.LEGACY_NAME not in [entry["name"] for entry in manifest["stores"]]
    assert accounts_folder.LEGACY_NAME not in made["unclassified"]


def test_the_old_folder_kept_by_a_filesystem_with_no_links_is_archived_as_accounts(services):
    data = Path(services.settings.paths.data_dir)
    _old_layout(data)                                                       # not renamed: accounts/ is missing
    made = services.backups.create_backup()
    members, _ = _members(services, made["name"])
    assert f"accounts/{VOICE}" in members and accounts_folder.LEGACY_NAME not in made["unclassified"]
    (data / accounts_folder.LEGACY_NAME / VOICE).write_bytes(b"changed")
    services.backups.restore_backup(made["name"])
    assert (data / accounts_folder.LEGACY_NAME / VOICE).read_bytes() == b"RIFF-voice"     # back where it is read
    assert not (data / "accounts").exists()


def _as_previous_version(services, name: str) -> str:
    """The archive rewritten as the previous version wrote it: the store and its members named Synthetic_Person."""
    source = services.backups.backup_dir / name
    old = source.with_name("carlegid_20200101_000000.zip")
    with zipfile.ZipFile(source) as reading, zipfile.ZipFile(old, "w") as writing:
        for member in reading.namelist():
            body = reading.read(member)
            if member == rules.MANIFEST_NAME:
                manifest = json.loads(body)
                for entry in manifest["stores"]:
                    entry["name"] = accounts_folder.LEGACY_NAME if entry["name"] == "accounts" else entry["name"]
                body = json.dumps(manifest).encode("utf-8")
            writing.writestr(member.replace("accounts/", f"{accounts_folder.LEGACY_NAME}/", 1)
                             if member.startswith("accounts/") else member, body)
    return old.name


def test_an_archive_of_the_previous_version_restores_into_accounts(services):
    data = Path(services.settings.paths.data_dir)
    _old_layout(data)
    accounts_folder.migrate(data)
    old = _as_previous_version(services, services.backups.create_backup()["name"])
    members, _ = _members(services, old)
    assert f"{accounts_folder.LEGACY_NAME}/{VOICE}" in members and not any(m.startswith("accounts/") for m in members)
    shutil.rmtree(data / "accounts" / ACCOUNT)
    result = services.backups.restore_backup(old)
    assert "accounts" in result["stores"] and accounts_folder.LEGACY_NAME not in result["skipped"]
    assert (data / "accounts" / VOICE).read_bytes() == b"RIFF-voice"
    assert (data / accounts_folder.LEGACY_NAME).is_symlink()                # the link left as it was


def test_an_archive_with_both_names_restores_the_new_one(tmp_path):
    for name, body in (("accounts", b"new"), (accounts_folder.LEGACY_NAME, b"old")):
        (tmp_path / name / ACCOUNT).mkdir(parents=True)
        (tmp_path / name / ACCOUNT / "a.txt").write_bytes(body)
    manifest = {"stores": [{"name": "accounts"}, {"name": accounts_folder.LEGACY_NAME}]}
    assert rules.renamed_stores(tmp_path, manifest)["stores"] == [{"name": "accounts"},
                                                                  {"name": accounts_folder.LEGACY_NAME}]
    assert (tmp_path / "accounts" / ACCOUNT / "a.txt").read_bytes() == b"new"
    assert rules.BY_NAME.get(accounts_folder.LEGACY_NAME) is None          # never restored by itself: skipped
