"""
The NAS / SMB and MQTT connectors (engine/integrations/connectors/smb.py, mqtt.py) offline: a fake smbclient module
(a share held in a dict) and a fake paho-mqtt client (no broker, no network). Paths stay inside the share, the
session is closed after every call, topics follow MQTT's wildcard rules, the subscription is bounded, publish and
the file writes exist only with writes: true and always ask. Also: the doctor rows of SSH / SMB / MQTT, and a
CarlEgid with them configured imports none of their libraries until a call.
"""

from __future__ import annotations

import asyncio
import errno
import json
import stat
import subprocess
import sys
import types
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.integrations.connectors import catalog, hub
from engine.integrations.connectors.config import Credential, ServiceConfig
from engine.integrations.connectors.mqtt import MqttRunner, check_topic
from engine.integrations.connectors.smb import SmbRunner, share_path
from engine.integrations.connectors.spec import ConnectorError
from engine.integrations.connectors.tool import ConnectorTool

ROOT = Path(__file__).resolve().parents[4]


def run(runner, name, **arguments):
    return asyncio.run(runner.call(runner.spec.operation(name), arguments))


# --------------------------------------------------------------------------- #
# SMB
# --------------------------------------------------------------------------- #

class FakeShare:
    """smbclient's functions over {UNC path: bytes | None (a folder)}."""

    def __init__(self):
        base = "\\\\192.168.1.20\\docs"
        self.files: dict[str, bytes | None] = {base: None, base + "\\reports": None,
                                               base + "\\reports\\q3.txt": "Q3: up 4 %".encode(),
                                               base + "\\photo.jpg": b"\xff\xd8\xff\x00" * 10}
        self.sessions: list = []
        self.closed: list = []

    def module(self):
        share = self
        module = types.ModuleType("smbclient")

        def register_session(server, username=None, password=None, port=445, encrypt=None, connection_timeout=60,
                             connection_cache=None):
            share.sessions.append({"server": server, "username": username, "password": password, "port": port,
                                   "encrypt": encrypt, "cache": connection_cache})
            if password == "bad-password":
                raise RuntimeError(f"STATUS_LOGON_FAILURE for {username} with {password}")

        def stat_result(path, **kwargs):
            if path not in share.files:
                raise OSError(errno.ENOENT, "No such file", path)
            data = share.files[path]
            mode = stat.S_IFDIR | 0o755 if data is None else stat.S_IFREG | 0o644
            return SimpleNamespace(st_mode=mode, st_size=0 if data is None else len(data), st_mtime=1_700_000_000,
                                   st_ctime=1_600_000_000)

        def scandir(path, **kwargs):
            for name in sorted(share.files):
                parent, _, leaf = name.rpartition("\\")
                if parent == path:
                    data = share.files[name]
                    yield SimpleNamespace(name=leaf, smb_info=SimpleNamespace(
                        file_attributes=0x10 if data is None else 0x20, end_of_file=len(data or b""),
                        last_write_time=datetime(2026, 10, 1, tzinfo=timezone.utc)))

        class Handle:
            def __init__(self, path, mode):
                self.path, self.mode, self.buffer = path, mode, b""

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                if "w" in self.mode or "x" in self.mode:
                    share.files[self.path] = self.buffer

            def read(self, size):
                return share.files[self.path][:size]

            def write(self, data):
                self.buffer += data

        def open_file(path, mode="r", **kwargs):
            if "x" in mode and path in share.files:
                raise OSError(errno.EEXIST, "STATUS_OBJECT_NAME_COLLISION", path)
            return Handle(path, mode)

        def mkdir(path, **kwargs):
            share.files[path] = None

        def remove(path, **kwargs):
            del share.files[path]

        def rmdir(path, **kwargs):
            if any(name.startswith(path + "\\") for name in share.files):
                raise OSError(errno.ENOTEMPTY, "STATUS_DIRECTORY_NOT_EMPTY", path)
            del share.files[path]

        def reset_connection_cache(fail_on_error=True, connection_cache=None):
            share.closed.append(connection_cache)

        module.__dict__.update(register_session=register_session, stat=stat_result, scandir=scandir,
                               open_file=open_file, mkdir=mkdir, remove=remove, rmdir=rmdir,
                               reset_connection_cache=reset_connection_cache)
        return module


def smb(tmp_path, monkeypatch, share: FakeShare, password="nas-password", **config) -> SmbRunner:
    monkeypatch.setitem(sys.modules, "smbclient", share.module())
    monkeypatch.setenv("CARLEGID_CONNECTOR_SMB", password)
    options = {"share": "docs", **config.pop("options", {})}
    service = ServiceConfig(name="smb", enabled=True, url="smb://192.168.1.20", account="max", options=options,
                            **config)
    return SmbRunner(catalog.get("smb"), service, Credential(service, tmp_path))


def test_smb_lists_stats_and_reads_inside_the_share(tmp_path, monkeypatch):
    share = FakeShare()
    runner = smb(tmp_path, monkeypatch, share)
    listing = run(runner, "list")
    assert [(item["name"], item["type"]) for item in listing["entries"]] == [("photo.jpg", "file"),
                                                                            ("reports", "dir")]
    assert run(runner, "stat", path="reports")["type"] == "dir"
    assert run(runner, "read", path="/reports/q3.txt") == {"path": "reports\\q3.txt", "text": "Q3: up 4 %",
                                                           "bytes": 10, "truncated": False}
    photo = run(runner, "read", path="photo.jpg", max_bytes=8)
    assert "base64" in photo and photo["truncated"] and photo["bytes"] == 40
    with pytest.raises(ConnectorError, match="is a folder"):
        run(runner, "read", path="reports")
    session = share.sessions[0]
    assert (session["server"], session["username"], session["password"], session["port"]) == (
        "192.168.1.20", "max", "nas-password", 445)
    assert len(share.closed) == 5 and all(cache is item["cache"] for cache, item in zip(share.closed, share.sessions))


@pytest.mark.parametrize("path", ["../other", "reports\\..\\..\\x", "a:stream", "re*", "a\x00b"])
def test_smb_paths_cannot_leave_the_share(path):
    with pytest.raises(ConnectorError):
        share_path(path)
    assert share_path("/reports//q3.txt") == "reports\\q3.txt" and share_path(".") == ""


def test_smb_needs_a_share_and_never_shows_the_password(tmp_path, monkeypatch):
    share = FakeShare()
    with pytest.raises(ConnectorError, match="options.share"):
        run(smb(tmp_path, monkeypatch, share, options={"share": "../c$"}), "list")
    with pytest.raises(ConnectorError) as error:
        run(smb(tmp_path, monkeypatch, share, password="bad-password"), "list")
    assert "bad-password" not in str(error.value) and "STATUS_LOGON_FAILURE" in str(error.value)
    assert share.closed                                   # closed after a failure too


def test_smb_writes_never_replace_unasked(tmp_path, monkeypatch):
    share = FakeShare()
    runner = smb(tmp_path, monkeypatch, share, writes=True)
    base = "\\\\192.168.1.20\\docs"
    assert run(runner, "mkdir", path="new")["ok"] and share.files[base + "\\new"] is None
    assert run(runner, "upload", path="new/a.txt", content="hello")["bytes"] == 5
    with pytest.raises(ConnectorError, match="exists"):
        run(runner, "upload", path="new/a.txt", content="again")
    run(runner, "upload", path="new/a.txt", content="again", overwrite=True)
    assert share.files[base + "\\new\\a.txt"] == b"again"
    with pytest.raises(ConnectorError, match="ENOTEMPTY|NOT_EMPTY"):
        run(runner, "remove", path="new")
    assert run(runner, "remove", path="new/a.txt")["removed"] == "file"
    assert run(runner, "remove", path="new")["removed"] == "dir"
    service = ServiceConfig(name="smb", enabled=True, url="smb://nas.lan", account="max", options={"share": "d"})
    assert ConnectorTool(catalog.get("smb"), service, Credential(service, tmp_path)).read_only


# --------------------------------------------------------------------------- #
# MQTT
# --------------------------------------------------------------------------- #

class FakeBroker:
    """A paho.mqtt.client stand-in: the client connects at the first loop() and receives the queued messages."""

    def __init__(self, messages=(), refuse=""):
        self.queued = list(messages)
        self.refuse = refuse
        self.clients: list = []
        self.published: list = []

    def module(self):
        broker = self
        module = types.ModuleType("paho.mqtt.client")
        module.CallbackAPIVersion = SimpleNamespace(VERSION1=1, VERSION2=2)
        module.error_string = lambda code: f"error {code}"

        class Info:
            rc = 0

            def is_published(self):
                return True

        class Client:
            def __init__(self, callback_api_version, client_id="", clean_session=None, reconnect_on_failure=True):
                assert callback_api_version == 2 and client_id.startswith("carlegid-") and not reconnect_on_failure
                self.calls: list = []
                self.state = "new"
                broker.clients.append(self)

            def username_pw_set(self, username, password=None):
                self.calls.append(("auth", username, password))

            def tls_set(self, ca_certs=None, cert_reqs=None):
                self.calls.append(("tls", ca_certs))

            def tls_insecure_set(self, value):
                self.calls.append(("insecure", value))

            def connect(self, host, port, keepalive=60):
                self.calls.append(("connect", host, port))
                self.state = "connecting"

            def subscribe(self, topics):
                self.calls.append(("subscribe", topics))
                self.state = "subscribed"

            def loop(self, timeout=1.0):
                if self.state == "connecting":
                    self.state = "connected"
                    reason = Refused(broker.refuse) if broker.refuse else SimpleNamespace(is_failure=False)
                    self.on_connect(self, None, {}, reason, None)
                elif self.state == "subscribed" and broker.queued:
                    topic, payload, retain = broker.queued.pop(0)
                    self.on_message(self, None, SimpleNamespace(topic=topic, payload=payload, qos=0, retain=retain))
                return 0

            def publish(self, topic, payload, qos=0, retain=False):
                broker.published.append((topic, payload, qos, retain))
                return Info()

            def disconnect(self):
                self.calls.append(("disconnect",))

        module.Client = Client
        return module


class Refused:
    is_failure = True

    def __init__(self, reason):
        self.reason = reason

    def __str__(self):
        return self.reason


def mqtt(tmp_path, monkeypatch, broker: FakeBroker, url="mqtt://192.168.1.30", **config) -> MqttRunner:
    monkeypatch.setitem(sys.modules, "paho.mqtt.client", broker.module())
    service = ServiceConfig(name="mqtt", enabled=True, url=url, timeout_s=5, **config)
    return MqttRunner(catalog.get("mqtt"), service, Credential(service, tmp_path))


def test_mqtt_subscribe_is_bounded_and_marks_binary_payloads(tmp_path, monkeypatch):
    broker = FakeBroker([("home/kitchen/temperature", b'{"c": 21.5}', True), ("cam/raw", b"\x00\x01\x02", False),
                         ("home/hall/temperature", b"x" * 100, False), ("never/read", b"late", False)])
    runner = mqtt(tmp_path, monkeypatch, broker)
    result = run(runner, "subscribe", topics=["home/+/temperature", "cam/#"], max_messages=3, payload_bytes=16)
    assert result["count"] == 3 and result["truncated"] is True
    first, binary, long = result["messages"]
    assert first == {"topic": "home/kitchen/temperature", "qos": 0, "retain": True, "text": '{"c": 21.5}',
                     "bytes": 11, "truncated": False}
    assert binary["base64"] == "AAEC" and long["truncated"] and len(long["text"]) == 16
    client = broker.clients[0]
    assert ("subscribe", [("home/+/temperature", 0), ("cam/#", 0)]) in client.calls
    assert client.calls[0] == ("connect", "192.168.1.30", 1883) and client.calls[-1] == ("disconnect",)
    assert not any(call[0] in ("auth", "tls") for call in client.calls)


@pytest.mark.parametrize("topic", ["a/#/b", "a/b#", "a/+b", "", "a\x00b"])
def test_mqtt_topic_filters_follow_the_wildcard_rules(topic):
    with pytest.raises(ConnectorError):
        check_topic(topic, wildcards=True)
    assert check_topic("a/+/c/#", wildcards=True) == "a/+/c/#" and check_topic("#", wildcards=True) == "#"
    with pytest.raises(ConnectorError, match="no wildcard"):
        check_topic("a/+/c", wildcards=False)


def test_mqtt_tls_credentials_and_a_refusal(tmp_path, monkeypatch):
    monkeypatch.setenv("CARLEGID_CONNECTOR_MQTT", "broker-secret")
    broker = FakeBroker(refuse="Not authorized")
    runner = mqtt(tmp_path, monkeypatch, broker, url="mqtts://192.168.1.30", account="carlegid",
                  ca_file="/etc/ca.pem")
    with pytest.raises(ConnectorError, match="refused the connection: Not authorized"):
        run(runner, "subscribe", topics=["a/b"], seconds=1)
    client = broker.clients[0]
    assert ("auth", "carlegid", "broker-secret") in client.calls and ("tls", "/etc/ca.pem") in client.calls
    assert ("connect", "192.168.1.30", 8883) in client.calls and ("insecure", True) not in client.calls
    insecure = FakeBroker()
    run(mqtt(tmp_path, monkeypatch, insecure, options={"tls": True}, verify_tls=False), "subscribe", topics=["a"],
        seconds=1)
    assert ("insecure", True) in insecure.clients[0].calls and ("connect", "192.168.1.30", 1883) in \
        insecure.clients[0].calls


def test_mqtt_publish_needs_writes_and_always_asks(tmp_path, monkeypatch):
    broker = FakeBroker()
    runner = mqtt(tmp_path, monkeypatch, broker, writes=True)
    assert run(runner, "publish", topic="home/lamp/set", payload='{"on": true}', qos=1)["ok"]
    assert broker.published == [("home/lamp/set", b'{"on": true}', 1, False)]
    with pytest.raises(ConnectorError, match="no wildcard"):
        run(runner, "publish", topic="home/#", payload="x")
    spec = catalog.get("mqtt")
    off = ServiceConfig(name="mqtt", enabled=True, url="mqtt://broker.lan")
    assert set(ConnectorTool(spec, off, Credential(off, tmp_path)).operations) == {"subscribe"}
    on = ServiceConfig(name="mqtt", enabled=True, url="mqtt://broker.lan", writes=True)
    tool = ConnectorTool(spec, on, Credential(on, tmp_path))
    assert tool.always_confirm({"operation": "publish"}, None) and not tool.always_confirm(
        {"operation": "subscribe"}, None)
    assert tool.keyword_only


# --------------------------------------------------------------------------- #
# Doctor and imports
# --------------------------------------------------------------------------- #

def settings_with(tmp_path, services):
    return SimpleNamespace(integrations={"connectors": {"services": services}},
                           paths=SimpleNamespace(data_dir=tmp_path))


def test_the_doctor_names_what_ssh_smb_and_mqtt_miss(tmp_path, monkeypatch):
    for name in ("SSH", "SMB", "MQTT"):
        monkeypatch.delenv(f"CARLEGID_CONNECTOR_{name}", raising=False)
    known = tmp_path / "known_hosts"
    settings = settings_with(tmp_path, {
        "ssh": {"enabled": True, "url": "ssh://192.168.1.10", "account": "max",
                "options": {"known_hosts": str(tmp_path / "missing_known_hosts")}},
        "smb": {"enabled": True, "url": "smb://192.168.1.20", "account": "max"},
        "mqtt": {"enabled": True}})
    rows = {name: (level, detail) for name, level, _, detail in hub.connector_rows(settings)}
    assert rows["ssh"][0] == "warn" and "CARLEGID_CONNECTOR_SSH" in rows["ssh"][1]
    assert "no known_hosts file" in rows["ssh"][1] and "library" not in rows["ssh"][1]     # asyncssh is present
    assert rows["smb"] == ("warn", "on but unused: no share (options.share) configured")
    assert rows["mqtt"][0] == "warn" and "no address" in rows["mqtt"][1]
    known.write_text("")
    (tmp_path / "secrets").mkdir()
    (tmp_path / "secrets" / "connector_ssh").write_text("pw")
    settings = settings_with(tmp_path, {
        "ssh": {"enabled": True, "url": "ssh://192.168.1.10", "account": "max",
                "options": {"known_hosts": str(known), "commands": ["uptime", "df"]}},
        "smb": {"enabled": True, "url": "smb://192.168.1.20", "options": {"share": "docs"}},
        "mqtt": {"enabled": True, "url": "mqtt://192.168.1.30"}})
    rows = {name: (level, detail) for name, level, _, detail in hub.connector_rows(settings)}
    assert rows["ssh"] == ("ok", "ready (read-only, commands: uptime, df)")
    assert rows["smb"] == ("warn", "on but unused: no account configured")
    assert rows["mqtt"] == ("ok", "ready (read-only)")                     # an anonymous broker needs no secret


def test_configured_protocol_connectors_import_no_library_until_called(tmp_path):
    script = f"""
import sys, json
from types import SimpleNamespace
from engine.integrations.connectors import hub
settings = SimpleNamespace(integrations={{"connectors": {{"services": {{
    "ssh": {{"enabled": True, "url": "ssh://192.168.1.10", "account": "max", "writes": True}},
    "smb": {{"enabled": True, "url": "smb://192.168.1.20", "account": "max", "options": {{"share": "d"}}}},
    "mqtt": {{"enabled": True, "url": "mqtt://192.168.1.30"}}}}}}}}, paths=SimpleNamespace(data_dir={str(tmp_path)!r}))
tools = hub.build_tools(settings)
hub.connector_rows(settings)
print(json.dumps({{"tools": [tool.name for tool in tools],
                  "loaded": sorted(name for name in ("asyncssh", "smbclient", "smbprotocol", "paho", "paho.mqtt.client",
                                                     "engine.integrations.connectors.sftp",
                                                     "engine.integrations.connectors.smb",
                                                     "engine.integrations.connectors.mqtt") if name in sys.modules)}}))
"""
    done = subprocess.run([sys.executable, "-c", script], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-2000:]
    result = json.loads(done.stdout.strip().splitlines()[-1])
    assert result["tools"] == ["connector_ssh", "connector_smb", "connector_mqtt"]
    assert result["loaded"] == ["engine.integrations.connectors.sftp"]      # the doctor's allow-list reader only
