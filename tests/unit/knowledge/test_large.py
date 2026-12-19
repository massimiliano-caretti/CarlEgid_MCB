"""
To-do list 2, block 6:

  L1  container sandbox backend (Podman / Docker) used ONLY when bubblewrap cannot isolate; the image must already be on
      the computer (never pulled); the arguments mirror the task profile (no network, no capabilities, limits);
  L2  IMAP mailbox as a document source: the chosen folders mirrored as .eml files (read-only, nothing marked as read),
      gone mails removed, indexed like a folder, offline mailbox reported without losing the index;
  L3  encrypted backups: AES-256-GCM in chunks with a scrypt key, the passphrase from outside the data folder; a wrong
      passphrase, a truncated or tampered archive are refused; plain and encrypted archives coexist and restore.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from engine.sandbox import core as sb

LOCAL = ("127.0.0.1", 50000)


def run(coro):
    return asyncio.run(coro)


# --------------------------------------------------------------------------- #
# L1: container backend
# --------------------------------------------------------------------------- #

@pytest.fixture()
def no_bubblewrap(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg-cache"))     # the container's per-project cache folders
    monkeypatch.setattr(sb.detection, "bwrap_works", lambda: False)
    monkeypatch.setattr(sb.detection, "bwrap_path", lambda: None)
    monkeypatch.setattr(sb.detection, "_probe_cache", {})


def fake_runtime(monkeypatch, name="podman", image_present=True):
    calls = []

    def which(program):
        return f"/usr/bin/{program}" if program == name else None

    def fake_run(argv, **kwargs):
        calls.append(list(argv))
        return SimpleNamespace(returncode=0 if image_present else 1, stdout=b"", stderr=b"")

    monkeypatch.setattr(sb.shutil, "which", which)
    monkeypatch.setattr(sb.subprocess, "run", fake_run)
    return calls


AGENT = SimpleNamespace(sandbox="task", sandbox_container="auto", sandbox_container_image="python:3.12-slim",
                        python_executable=None, sandbox_toolchains=[])


def test_container_backend_only_when_the_image_is_already_there(no_bubblewrap, monkeypatch):
    calls = fake_runtime(monkeypatch, image_present=False)
    assert not sb.container_ready(AGENT) and not sb.isolation_available(AGENT)
    status = sb.sandbox_status(AGENT)
    assert status["backend"] == "none" and status["container"]["hint"] == "podman pull python:3.12-slim"
    assert all("pull" not in argv for argv in calls)                    # never downloaded by CarlEgid
    off = SimpleNamespace(**{**vars(AGENT), "sandbox_container": "off"})
    assert not sb.container_ready(off)


def test_container_arguments_mirror_the_task_profile(no_bubblewrap, monkeypatch, tmp_path):
    fake_runtime(monkeypatch, name="podman")
    assert sb.container_ready(AGENT) and sb.isolation_available(AGENT)
    status = sb.sandbox_status(AGENT)
    assert status["backend"] == "container" and status["isolation"] and "container" in status["warning"]
    workspace, project = tmp_path / "ws", tmp_path / "proj"
    workspace.mkdir()
    limits = sb.ResourceLimits(cpu_s=60, memory_mb=1024, open_files=256, processes=64, file_size_mb=100)
    prefix = sb.sandbox_prefix("task", workspace, extra_writable=[project], network=False, agent=AGENT, limits=limits)
    assert prefix[:3] == ["/usr/bin/podman", "run", "--rm"]
    assert ["--network", "none"] == prefix[prefix.index("--network"):prefix.index("--network") + 2]
    assert "--cap-drop" in prefix and "no-new-privileges" in prefix and "--userns" in prefix
    assert ["--memory", "1024m"] == prefix[prefix.index("--memory"):prefix.index("--memory") + 2]
    assert "--pids-limit" in prefix and f"{workspace.resolve()}:{workspace.resolve()}" in prefix
    assert f"{project.resolve()}:{project.resolve()}" in prefix and project.is_dir()
    assert prefix[-1] == "python:3.12-slim" and not any("TOKEN" in part for part in prefix)
    online = sb.sandbox_prefix("task", workspace, network=True, agent=AGENT)
    assert "--network" not in online                                    # the engine's default network (rootless: pasta)
    assert sb._backend_name(prefix) == "container:podman" and sb._backend_name(["/usr/bin/bwrap"]) == "bubblewrap"


def test_bubblewrap_wins_over_the_container(monkeypatch, tmp_path):
    monkeypatch.setattr(sb.detection, "bwrap_works", lambda: True)
    monkeypatch.setattr(sb.detection, "bwrap_path", lambda: "/usr/bin/bwrap")
    monkeypatch.setattr(sb.detection, "container_ready", lambda agent=None: pytest.fail("the container must not be probed"))
    prefix = sb.sandbox_prefix("task", tmp_path, agent=AGENT)
    assert prefix[0] == "/usr/bin/bwrap" or prefix[0].endswith(("bwrap-seccomp.sh", "bwrap-scoped.sh"))  # SEC-3, SBX-IPC-2


def test_docker_uses_the_user_id_and_the_settings_know_the_backend(no_bubblewrap, monkeypatch, tmp_path):
    from engine.core.settings import AgentSettings

    fake_runtime(monkeypatch, name="docker")
    prefix = sb.sandbox_prefix("task", tmp_path, agent=AGENT, gpu=True)
    assert "--user" in prefix and "--gpus" not in prefix and "--userns" not in prefix   # GPU off by default
    with_gpu = SimpleNamespace(**{**vars(AGENT), "sandbox_container_gpu": True})
    assert "--gpus" in sb.sandbox_prefix("task", tmp_path, agent=with_gpu, gpu=True)
    defaults = AgentSettings()
    assert defaults.sandbox_container == "auto" and defaults.sandbox_container_image


# --------------------------------------------------------------------------- #
# L2: IMAP mailbox source
# --------------------------------------------------------------------------- #

def mail(subject: str, body: str) -> bytes:
    return (f"From: Anna <anna@example.com>\r\nTo: me@example.com\r\nSubject: {subject}\r\n"
            f"Date: Tue, 06 Oct 2026 10:00:00 +0000\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n{body}\r\n").encode()


class FakeImap:
    """Enough IMAP for the mirror: LIST, STATUS, EXAMINE, UID SEARCH / FETCH; records what was asked."""

    def __init__(self, boxes: dict[str, dict[int, bytes]], validity: str = "7"):
        self.boxes, self.validity, self.selected = boxes, validity, None
        self.commands: list[tuple] = []

    def list(self):
        return "OK", [b'(\\HasNoChildren) "/" "INBOX"', b'(\\HasNoChildren) "/" "Work"', b'(\\Noselect) "/" "[Gmail]"']

    def status(self, folder, what):
        return "OK", [f"{folder} (UIDVALIDITY {self.validity})".encode()]

    def select(self, folder, readonly=False):
        self.commands.append(("select", folder, readonly))
        self.selected = folder.strip('"')
        return "OK", [b"1"]

    def uid(self, command, *args):
        self.commands.append(("uid", command, *args))
        box = self.boxes[self.selected]
        if command == "search":
            return "OK", [" ".join(str(u) for u in sorted(box)).encode()]
        if command == "fetch":
            assert "PEEK" in args[1]                                  # never marks a mail as read
            parts = []
            for uid in (int(u) for u in args[0].split(",")):
                parts += [(f"{uid} (UID {uid} RFC822.SIZE {len(box[uid])} BODY[] {{{len(box[uid])}}}".encode(), box[uid]), b")"]
            return "OK", parts
        raise AssertionError(command)

    def logout(self):
        return "BYE", []


def account():
    from engine.knowledge.mail_source import MailAccount
    return MailAccount("imap.example.com", 993, "me", "secret")


def test_mirror_follows_the_mailbox_read_only(tmp_path):
    from engine.knowledge.mail_source import folder_slug, list_folders, sync_mailbox

    boxes = {"INBOX": {1: mail("Offer", "The offer is 1200 euro."), 2: mail("Invoice", "Invoice 42 due in March.")},
             "Work": {5: mail("Kick-off", "The kick-off is on Monday.")}}
    imap = FakeImap(boxes)
    assert list_folders(account(), connect=lambda a: imap) == ["INBOX", "Work"]
    target = tmp_path / "mirror"
    stats = sync_mailbox(account(), ["INBOX", "Work"], target, connect=lambda a: imap)
    assert stats == {"folders": 2, "mails": 3, "added": 3, "removed": 0}
    assert sorted(p.name for p in target.iterdir()) == ["INBOX__7_1.eml", "INBOX__7_2.eml", "Work__7_5.eml"]
    assert all(readonly for kind, _, readonly in [c for c in imap.commands if c[0] == "select"])
    assert not any(c[1] == "store" for c in imap.commands if c[0] == "uid")

    del boxes["INBOX"][1]                                              # moved away on the server
    again = sync_mailbox(account(), ["INBOX", "Work"], target, connect=lambda a: FakeImap(boxes))
    assert again["added"] == 0 and again["removed"] == 1 and not (target / "INBOX__7_1.eml").exists()
    renumbered = sync_mailbox(account(), ["INBOX"], target, connect=lambda a: FakeImap(boxes, validity="9"))
    assert renumbered["added"] == 1 and sorted(p.name for p in target.iterdir()) == ["INBOX__9_2.eml"]
    assert sync_mailbox(account(), ["INBOX"], target, max_per_folder=1,
                        connect=lambda a: FakeImap({"INBOX": {3: mail("a", "x"), 4: mail("b", "y")}}))["mails"] == 1
    assert folder_slug("[Gmail]/Sent Mail") == "Gmail_Sent_Mail"


def test_account_comes_from_the_email_settings_and_its_environment_variable(monkeypatch):
    from engine.core.settings import EmailSettings
    from engine.knowledge.mail_source import MailAccount, MailSourceError

    settings = EmailSettings(username="me@example.com", password_env_var="CARLEGID_TEST_MAIL_PASSWORD")
    monkeypatch.delenv("CARLEGID_TEST_MAIL_PASSWORD", raising=False)
    with pytest.raises(MailSourceError, match="CARLEGID_TEST_MAIL_PASSWORD"):
        MailAccount.from_settings(settings)
    monkeypatch.setenv("CARLEGID_TEST_MAIL_PASSWORD", "pw")
    assert MailAccount.from_settings(settings).password == "pw"
    with pytest.raises(MailSourceError):
        MailAccount.from_settings(EmailSettings(username="", address=""))


@pytest.fixture()
def api(isolated_settings):
    from engine.main import create_app

    application = create_app()
    with TestClient(application, client=LOCAL) as client:
        client.services = application.state.services
        yield client


def test_mailbox_source_is_indexed_and_searchable(api, monkeypatch):
    services = api.services
    knowledge = services.knowledge
    boxes = {"INBOX": {1: mail("Offer from Rossi", "The offer for the roof repair is 1200 euro, valid until March.")},
             "Work": {2: mail("Kick-off", "The project kick-off meeting is on Monday at nine in room B.")}}

    class Syncer:
        def __init__(self):
            self.offline = False

        def folders(self):
            return ["INBOX", "Work"]

        def sync(self, folders, target):
            from engine.knowledge.mail_source import MailSourceError, sync_mailbox
            if self.offline:
                raise MailSourceError("IMAP: OSError: network unreachable")
            return sync_mailbox(account(), folders, target, connect=lambda a: FakeImap(boxes))

    syncer = Syncer()
    knowledge.mail_syncer = syncer

    async def embed(model, texts):
        return [[float(len(t) % 7) + 1.0, 1.0, 0.5] for t in texts]
    monkeypatch.setattr(services.ollama, "embed", embed)

    assert api.get("/api/knowledge/mail/folders").json() == {"folders": ["INBOX", "Work"]}
    assert api.post("/api/knowledge/mail", json={"folders": []}).status_code == 400
    source = knowledge.add_mail_source(["INBOX", "Work"], None)
    assert source["kind"] == "mail" and source["folders"] == ["INBOX", "Work"] and "remote" not in source
    assert Path(source["path"]).parent == knowledge.mail_dir.resolve()
    # In the engine's own event loop (the client's portal): its connections live and close with it
    stats = api.portal.call(knowledge.index_source, source["id"])
    assert stats["files"] == 2 and stats["chunks"] >= 2
    hits = api.portal.call(knowledge.search, "roof repair offer", None)
    assert any("1200 euro" in hit.text for hit in hits)
    assert knowledge.document_path_for(str(Path(source["path"]) / "INBOX__7_1.eml"), None) is not None

    # The same user adds the mailbox again with other folders: one source, folders changed
    again = knowledge.add_mail_source(["Work"], None)
    assert again["id"] == source["id"] and again["folders"] == ["Work"]
    api.portal.call(knowledge.index_source, source["id"])
    assert knowledge.get_source(source["id"])["file_count"] == 1

    # Offline: the index keeps what it has, the panel gets a notice
    syncer.offline = True
    api.portal.call(knowledge.index_source, source["id"])
    listed = next(s for s in knowledge.list_sources(None) if s["id"] == source["id"])
    assert listed["file_count"] == 1 and "could not be read" in listed["notice"]["text"]
    assert knowledge.remove_source(source["id"], None) and not Path(source["path"]).exists()


# --------------------------------------------------------------------------- #
# L3: encrypted backups
# --------------------------------------------------------------------------- #

def test_encryption_round_trip_and_refusals(tmp_path):
    from engine.maintenance import backup_crypto as bc

    plain = tmp_path / "a.zip"
    plain.write_bytes(bytes(range(256)) * 300)
    sealed, back = tmp_path / "a.zip.enc", tmp_path / "back.zip"
    bc.encrypt_file(plain, sealed, "correct horse", chunk_bytes=10_000)
    assert bc.is_encrypted_backup(sealed) and not bc.is_encrypted_backup(plain)
    assert bytes(range(256)) * 2 not in sealed.read_bytes()
    bc.decrypt_file(sealed, back, "correct horse")
    assert back.read_bytes() == plain.read_bytes()
    with pytest.raises(bc.BackupCryptoError, match="Wrong passphrase"):
        bc.decrypt_file(sealed, back, "wrong")
    data = sealed.read_bytes()
    (tmp_path / "cut.enc").write_bytes(data[:-40])
    with pytest.raises(bc.BackupCryptoError):
        bc.decrypt_file(tmp_path / "cut.enc", back, "correct horse")
    tampered = bytearray(data)
    tampered[bc.HEADER_BYTES + 20] ^= 1
    (tmp_path / "bad.enc").write_bytes(bytes(tampered))
    with pytest.raises(bc.BackupCryptoError):
        bc.decrypt_file(tmp_path / "bad.enc", back, "correct horse")
    with pytest.raises(bc.BackupCryptoError):
        bc.encrypt_file(plain, sealed, "")


def test_passphrase_must_live_outside_the_data_folder(tmp_path, monkeypatch):
    from engine.maintenance import backup_crypto as bc

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    inside, outside = data_dir / "key.txt", tmp_path / "key.txt"
    inside.write_text("pw-inside", encoding="utf-8")
    outside.write_text("pw-outside\n", encoding="utf-8")
    monkeypatch.delenv("CARLEGID_TEST_BACKUP_PASS", raising=False)

    def settings(file=""):
        return SimpleNamespace(paths=SimpleNamespace(data_dir=data_dir),
                               backup=SimpleNamespace(passphrase_env_var="CARLEGID_TEST_BACKUP_PASS", passphrase_file=file))
    assert bc.passphrase_from(settings()) == "" and bc.passphrase_source(settings()) == ""
    assert bc.passphrase_from(settings(str(outside))) == "pw-outside" and bc.passphrase_source(settings(str(outside))) == "file"
    with pytest.raises(bc.BackupCryptoError, match="outside the data folder"):
        bc.passphrase_from(settings(str(inside)))
    monkeypatch.setenv("CARLEGID_TEST_BACKUP_PASS", "from-env")
    assert bc.passphrase_from(settings(str(outside))) == "from-env" and bc.passphrase_source(settings()) == "env"


def test_encrypted_backups_are_created_listed_and_restored(services, monkeypatch):
    manager = services.backups
    plain = manager.create_backup()
    assert plain["name"].endswith(".zip") and not plain["encrypted"]

    services.settings.backup.encrypt = True
    services.settings.backup.passphrase_env_var = "CARLEGID_TEST_BACKUP_PASS"
    monkeypatch.delenv("CARLEGID_TEST_BACKUP_PASS", raising=False)
    from engine.maintenance.backup_crypto import BackupCryptoError
    with pytest.raises(BackupCryptoError, match="passphrase"):
        manager.create_backup()                                        # no silent plain backup when encryption is on
    assert manager.encryption()["problem"]

    monkeypatch.setenv("CARLEGID_TEST_BACKUP_PASS", "s3cret phrase")
    chat = services.conversations.create_conversation(title="Before the backup")
    sealed = manager.create_backup()
    assert sealed["name"].endswith(".zip.enc") and sealed["encrypted"]
    archive = manager.backup_dir / sealed["name"]
    assert not zipfile.is_zipfile(archive) and b"Before the backup" not in archive.read_bytes()
    listed = {b["name"]: b["encrypted"] for b in manager.list_backups()}
    assert listed[plain["name"]] is False and listed[sealed["name"]] is True
    info = manager.encryption()
    assert info["enabled"] and info["passphrase_source"] == "env" and not info["problem"] and "s3cret" not in json.dumps(info)

    services.conversations.delete_conversation(chat["id"])
    result = manager.restore_backup(sealed["name"])
    assert result["restored"] == sealed["name"]
    assert services.conversations.get_conversation(chat["id"]) is not None

    monkeypatch.setenv("CARLEGID_TEST_BACKUP_PASS", "another phrase")
    with pytest.raises(BackupCryptoError):
        manager.restore_backup(sealed["name"])


def test_backup_routes_report_encryption_problems(api, monkeypatch):
    services = api.services
    services.settings.backup.encrypt = True
    services.settings.backup.passphrase_env_var = "CARLEGID_TEST_BACKUP_PASS"
    monkeypatch.delenv("CARLEGID_TEST_BACKUP_PASS", raising=False)
    assert api.get("/api/backups/encryption").json()["enabled"] is True
    assert api.post("/api/backups").status_code == 409
    monkeypatch.setenv("CARLEGID_TEST_BACKUP_PASS", "pw")
    created = api.post("/api/backups").json()
    assert created["encrypted"]
    monkeypatch.setenv("CARLEGID_TEST_BACKUP_PASS", "other")
    assert api.post(f"/api/backups/{created['name']}/restore").status_code == 409
