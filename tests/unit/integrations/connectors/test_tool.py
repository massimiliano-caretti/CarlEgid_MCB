"""
The catalogue and the tools of the native connectors (engine/integrations/connectors/catalog.py, tool.py, hub.py):
every entry is a valid MCP descriptor that passes the description lint, the writes exist only when the owner turned
them on and always ask, nothing is registered (no tool, no schema token) while no connector is on, the doctor names
what is missing, and the settings section is checked like the others.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest
from jsonschema import Draft202012Validator

from engine.core.settings.integration_sections import config_problems
from engine.integrations.connectors import catalog, hub
from engine.integrations.connectors.config import Credential, ServiceConfig
from engine.integrations.connectors.rest import RestRunner
from engine.integrations.connectors.spec import NATIVE, PLANNED
from engine.integrations.connectors.tool import ConnectorTool
from engine.security.permissions.permission_manager import PermissionManager
from engine.tools.framework.definition import TOOL_NAME_PATTERN, ToolDefinition
from engine.tools.framework.registry import ToolRegistry
from tests.unit.tools.framework.test_tool_descriptions import findings_of

NATIVE_SPECS = catalog.native()


def tool_for(spec, tmp_path, writes=True, transport=None, **config) -> ConnectorTool:
    service = ServiceConfig(name=spec.name, enabled=True, writes=writes, url=config.pop("url", "http://h.lan"),
                            **config)
    return ConnectorTool(spec, service, Credential(service, tmp_path), transport=transport)


def settings_with(tmp_path, services: dict):
    return SimpleNamespace(integrations={"connectors": {"services": services}},
                           paths=SimpleNamespace(data_dir=tmp_path))


def test_the_catalogue_covers_cn_1_to_cn_4():
    names = set(catalog.CATALOG)
    assert {"google", "microsoft365", "nextcloud", "dropbox", "box", "paperless", "obsidian", "joplin"} <= names
    assert {"todoist", "asana", "trello", "clickup", "airtable", "baserow"} <= names
    assert {"mysql", "mongodb", "redis", "duckdb", "qdrant", "elasticsearch", "opensearch"} <= names
    assert {"docker", "podman", "kubernetes", "proxmox", "ssh", "smb", "s3", "grafana", "prometheus", "loki",
            "jenkins", "aws", "azure", "gcp"} <= names
    for spec in catalog.CATALOG.values():
        assert spec.docs and spec.summary
        if spec.status == PLANNED:
            assert spec.notes and not spec.operations
        else:
            assert spec.status == NATIVE and spec.operations
        if spec.base_url:
            assert spec.base_url.startswith("https://")
        assert all(op.base.startswith(("https://", "{url}")) for op in spec.operations if op.base)
    rows = {row["name"]: row for row in catalog.catalogue_rows()}
    assert rows["google"]["auth"] == "oauth2" and rows["duckdb"]["dependency"] == "duckdb"


@pytest.mark.parametrize("spec", NATIVE_SPECS, ids=lambda spec: spec.name)
def test_every_connector_tool_is_a_valid_descriptor_and_lint_clean(spec, tmp_path):
    tool = tool_for(spec, tmp_path)
    definition = tool.definition()
    assert TOOL_NAME_PATTERN.match(definition.name) and len(definition.description) <= 1200
    Draft202012Validator.check_schema(definition.input_schema)
    assert findings_of(definition, "args") == set()
    for name, operation in tool.operations.items():
        Draft202012Validator.check_schema(dict(operation.args))
        found = findings_of(ToolDefinition(name=f"op_{name}", description=operation.summary,
                                           input_schema=dict(operation.args)))
        assert {item for item in found if not item.startswith("shapeless-object")} == set(), (name, found)
    assert tool.owner_only and tool.group == "connectors"


@pytest.mark.parametrize("spec", NATIVE_SPECS, ids=lambda spec: spec.name)
def test_writes_are_offered_only_when_turned_on_and_always_ask(spec, tmp_path):
    reading = tool_for(spec, tmp_path, writes=False)
    writes = {op.name for op in spec.operations if op.write}
    assert not writes & set(reading.operations)
    full = tool_for(spec, tmp_path, writes=True)
    for name in writes:
        assert full.always_confirm({"operation": name, "args": {}}, None)
    for name in set(reading.operations):
        assert not full.always_confirm({"operation": name, "args": {}}, None)


def test_a_write_named_while_writes_are_off_is_refused_saying_why(tmp_path):
    tool = tool_for(catalog.get("todoist"), tmp_path, writes=False)
    result = asyncio.run(tool.run({"operation": "task_close", "args": {"task_id": "1"}}, None))
    assert not result.ok and "writes are off" in result.output and result.error_kind == "invalid_input"


def test_a_call_returns_the_answer_as_text_and_structured(tmp_path, monkeypatch):
    monkeypatch.setenv("CARLEGID_CONNECTOR_TODOIST", "secret-token-1234")
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"results": [{"id": "1"}]}))
    tool = tool_for(catalog.get("todoist"), tmp_path, transport=transport)
    result = asyncio.run(tool.run({"operation": "projects", "args": {}}, None))
    assert result.ok and '"id": "1"' in result.output and result.structured == {"results": [{"id": "1"}]}
    assert "secret-token-1234" not in result.output
    assert tool.remote_destination({"operation": "projects"}, None) == "the Todoist connector"
    assert tool.status()["secret"] == "env" and "secret-token-1234" not in str(tool.status())


def test_local_connectors_send_nothing_outside(tmp_path):
    vault = tool_for(catalog.get("obsidian"), tmp_path, options={"vault": str(tmp_path)})
    assert vault.remote_destination({"operation": "read"}, None) == ""
    assert tool_for(catalog.get("duckdb"), tmp_path).remote_destination({"operation": "query"}, None) == ""


def test_a_self_hosted_address_still_meets_the_ssrf_guard(tmp_path):
    spec = catalog.get("paperless")
    service = ServiceConfig(name="paperless", enabled=True, url="http://169.254.169.254")
    rest = RestRunner(spec, service, Credential(service, tmp_path))           # the real guard: no transport
    assert "link-local" in asyncio.run(rest._check("http://169.254.169.254/api/tags/"))
    lan = RestRunner(spec, ServiceConfig(name="paperless", url="http://192.168.1.20:8000"), rest.credential)
    assert asyncio.run(lan._check("http://192.168.1.20:8000/api/tags/")) is None


def test_nothing_is_registered_while_no_connector_is_on(tmp_path):
    registry = ToolRegistry([])
    settings = settings_with(tmp_path, {"todoist": {"enabled": False}, "google": {}})
    assert hub.install(registry, PermissionManager({}), settings) == [] and registry.all() == []


def test_enabled_connectors_get_one_tool_with_their_policy_and_problems_get_none(tmp_path, caplog, monkeypatch):
    registry, permissions = ToolRegistry([]), PermissionManager({"connector_asana": "ask"})
    # Every catalogue entry is written now (2026-10-29): a planned one is made up to keep that refusal tested
    monkeypatch.setitem(catalog.CATALOG, "future", replace(catalog.get("todoist"), name="future", status=PLANNED,
                                                           notes="to write"))
    settings = settings_with(tmp_path, {
        "todoist": {"enabled": True, "permission": "auto"}, "asana": {"enabled": True, "permission": "auto"},
        "paperless": {"enabled": True}, "future": {"enabled": True}, "nosuch": {"enabled": True}})
    assert hub.install(registry, permissions, settings) == ["connector_todoist", "connector_asana"]
    assert permissions.policy_for("connector_todoist") == "auto"
    assert permissions.policy_for("connector_asana") == "ask"                   # the owner's own entry wins
    assert "no address" in caplog.text and "planned" in caplog.text and "not in the connector catalogue" in caplog.text
    assert [row["name"] for row in hub.statuses(registry)] == ["todoist", "asana"]


def test_the_doctor_names_the_missing_secret_library_tls_and_who_goes_online(tmp_path, monkeypatch):
    monkeypatch.delenv("CARLEGID_CONNECTOR_TODOIST", raising=False)
    monkeypatch.setattr(hub, "_dependency_missing", lambda module: module == "duckdb")
    settings = settings_with(tmp_path, {
        "todoist": {"enabled": True}, "duckdb": {"enabled": True},
        "proxmox": {"enabled": True, "url": "https://pve.lan:8006", "verify_tls": False},
        "paperless": {"enabled": True}, "asana": {"enabled": False}})
    (tmp_path / "secrets").mkdir()
    (tmp_path / "secrets" / "connector_proxmox").write_text("root@pam!carlegid=uuid")
    rows = {name: (level, detail) for name, level, _, detail in hub.connector_rows(settings)}
    assert rows["todoist"][0] == "warn" and "CARLEGID_CONNECTOR_TODOIST" in rows["todoist"][1]
    assert "pip install duckdb" in rows["duckdb"][1]
    assert "verification is OFF" in rows["proxmox"][1] and "uuid" not in str(rows)
    assert "no address" in rows["paperless"][1] and "asana" not in rows
    assert rows["online"] == ("info", "These connectors talk to services on the Internet: Todoist")


def test_the_doctor_lists_nothing_without_connectors():
    from engine.maintenance.doctor_capabilities import connector_checks

    assert connector_checks(SimpleNamespace(settings=SimpleNamespace(integrations={}))) == []


def test_connector_settings_are_checked_by_key_and_type():
    settings = SimpleNamespace(integrations={"connectors": {"services": {"todoist": {"enabeld": True,
                                                                                     "writes": "yes"}}}},
                               calendar={}, agent=SimpleNamespace(specialists={}), mcp_servers={})
    assert config_problems(settings) == [
        "integrations.connectors.services.todoist.enabeld: unknown key (did you mean `enabled`?)",
        "integrations.connectors.services.todoist.writes: expected true / false, found text"]
