"""
The CN-5 (science / ML), CN-6 (design / automation) and CN-7 (CRM / commerce) entries of the native connector
catalogue, offline: every service is an httpx.MockTransport that records the requests.

  - the declarations: valid argument schemas, read-only entries (Stripe, Shopify) without a single write operation,
    Shopify's fixed GraphQL texts without a mutation, Odoo without unlink;
  - off = nothing: no connector turned on, or one turned on without its address / options, registers no tool;
  - on: one keyword-only, owner-only tool outside the default set (the schema-token baseline is unchanged); reads by
    default, write operations only with `writes: true` and then asked at every call (Stripe / Shopify: never);
  - the request: fixed host or the owner's address, the owner's options in the address (plain names only), checked
    path values (no "..", "/", "?"), the secret only in the auth header and never in an error, no redirect followed;
  - the doctor rows say which connectors go online, or what they lack.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from engine.integrations.connectors import catalog, hub
from engine.integrations.connectors.catalog_commerce import SHOPIFY_QUERIES
from engine.integrations.connectors.config import Credential, ServiceConfig
from engine.integrations.connectors.rest import MAX_BYTES, RestRunner
from engine.integrations.connectors.spec import (AUTOMATION, COMMERCE, SCIENCE, ConnectorError, ConnectorSpec,
                                                 Operation)
from engine.integrations.connectors.tool import ConnectorTool
from engine.security.permissions.permission_manager import PermissionManager
from engine.tools.framework.registry import ToolRegistry, default_tools

TOKEN = "tok-very-secret-123456"
NEW = [spec for spec in catalog.CATALOG.values() if spec.group in (SCIENCE, AUTOMATION, COMMERCE)]


class Recorder:
    def __init__(self, answer=None, status=200, headers=None, content=None):
        self.requests: list[httpx.Request] = []
        self._answer, self._status, self._headers, self._content = answer, status, headers or {}, content

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self._content is not None:
            return httpx.Response(self._status, content=self._content, headers=self._headers)
        return httpx.Response(self._status, json=self._answer if self._answer is not None else {}, headers=self._headers)

    @property
    def transport(self):
        return httpx.MockTransport(self)


@pytest.fixture(autouse=True)
def _no_env_secrets(monkeypatch):
    for spec in NEW:
        monkeypatch.delenv(ServiceConfig(name=spec.name).env_var, raising=False)


def runner(name, tmp_path, monkeypatch, recorder, secret=TOKEN, **config) -> RestRunner:
    service = ServiceConfig(name=name, enabled=True, **config)
    if secret:
        monkeypatch.setenv(service.env_var, secret)
    return RestRunner(catalog.get(name), service, Credential(service, tmp_path), transport=recorder.transport)


def call(name, operation, tmp_path, monkeypatch, recorder=None, secret=TOKEN, args=None, **config):
    recorder = recorder or Recorder()
    rest = runner(name, tmp_path, monkeypatch, recorder, secret=secret, **config)
    return asyncio.run(rest.call(rest.spec.operation(operation), dict(args or {}))), recorder


def settings_with(tmp_path, services: dict):
    return SimpleNamespace(integrations={"connectors": {"services": services}},
                           paths=SimpleNamespace(data_dir=tmp_path))


# --------------------------------------------------------------------------- #
# Declarations
# --------------------------------------------------------------------------- #

def test_the_catalogue_covers_cn_5_to_cn_7():
    assert {spec.name for spec in NEW} == {"huggingface", "zenodo", "osf", "kaggle", "mlflow", "zotero", "figma",
                                           "n8n", "node_red", "mqtt", "hubspot", "salesforce", "odoo", "stripe", "shopify"}
    rows = {row["name"]: row for row in catalog.catalogue_rows()}
    assert rows["zotero"]["todo"] == "CN-5" and rows["n8n"]["todo"] == "CN-6" and rows["odoo"]["todo"] == "CN-7"


@pytest.mark.parametrize("spec", NEW, ids=lambda spec: spec.name)
def test_declarations_are_well_formed(spec):
    assert spec.docs.startswith("https://") and spec.keywords and spec.secret_hint
    assert spec.base_url.startswith("https://") or spec.self_hosted
    for op in spec.operations:
        assert op.method in ("GET", "POST", "PATCH"), op.name
        assert set(op.required) <= set(op.args), op.name
        names = {item.partition("=")[0] for item in op.query + (() if op.prepare else op.body)}
        assert names <= set(op.args), op.name
        assert op.schema()["additionalProperties"] is False
    if spec.read_only:
        assert not any(op.write for op in spec.operations)


def test_payments_are_read_only_and_shopify_sends_no_mutation(tmp_path):
    for name in ("stripe", "shopify"):
        spec = catalog.get(name)
        tool = ConnectorTool(spec, ServiceConfig(name=name, enabled=True, writes=True, options={"shop": "s"}),
                             Credential(ServiceConfig(name=name), tmp_path))
        assert spec.read_only and tool.read_only and set(tool.operations) == {op.name for op in spec.operations}
    assert all("mutation" not in query.lower() for query in SHOPIFY_QUERIES.values())
    odoo = catalog.get("odoo")
    assert not any("unlink" in op.name or op.path.endswith("/unlink") for op in odoo.operations)
    with pytest.raises(ValueError, match="read-only"):
        ConnectorSpec(name="x", label="X", group=COMMERCE, summary="s", docs="https://x", read_only=True,
                      operations=(Operation("pay", "Pay", method="POST", path="/pay", write=True),))


# --------------------------------------------------------------------------- #
# Off = nothing; on = one keyword-only tool outside the default set
# --------------------------------------------------------------------------- #

def test_nothing_is_registered_when_off_or_not_configured(tmp_path):
    registry = ToolRegistry([])
    settings = settings_with(tmp_path, {"hubspot": {"enabled": False}, "n8n": {"enabled": True},
                                        "zotero": {"enabled": True}, "shopify": {"enabled": True},
                                        "kaggle": {"enabled": True}})   # no url, library_id, shop, account
    assert hub.install(registry, PermissionManager({}), settings) == [] and registry.all() == []
    assert hub.keyword_entries(registry) == []
    problems = {name: hub.problem_of(config) for name, config in hub.configured(settings).items()}
    assert "no address" in problems["n8n"] and "options.library_id" in problems["zotero"]
    assert "options.shop" in problems["shopify"] and "account" in problems["kaggle"]
    wrong = ServiceConfig(name="zotero", enabled=True, options={"library_id": "1", "library_type": "teams"})
    assert "users, groups" in hub.problem_of(wrong)


def test_a_connector_turned_on_gets_one_keyword_only_owner_only_tool(tmp_path):
    registry = ToolRegistry([])
    assert hub.install(registry, None, settings_with(tmp_path, {"huggingface": {"enabled": True}})) == [
        "connector_huggingface"]
    tool = registry.get("connector_huggingface")
    assert tool.keyword_only and tool.owner_only and tool.read_only and tool.group == "connectors"
    assert hub.keyword_entries(registry) == [(catalog.get("huggingface").keywords, ("connector_huggingface",))]
    assert not any(t.name.startswith("connector_") for t in default_tools())    # the schema baseline is unchanged


def test_writes_exist_only_with_writes_on_and_always_ask(tmp_path):
    spec = catalog.get("n8n")
    reader = ConnectorTool(spec, ServiceConfig(name="n8n", url="http://127.0.0.1:5678"),
                           Credential(ServiceConfig(name="n8n"), tmp_path))
    assert "activate" not in reader.input_schema["properties"]["operation"]["enum"] and reader.read_only
    writer = ConnectorTool(spec, ServiceConfig(name="n8n", url="http://127.0.0.1:5678", writes=True),
                           Credential(ServiceConfig(name="n8n"), tmp_path))
    assert "activate" in writer.operations and not writer.read_only
    assert writer.always_confirm({"operation": "activate"}, None)
    assert writer.requires_confirmation({"operation": "activate"}, None)
    assert not writer.always_confirm({"operation": "workflows"}, None)
    assert writer.always_confirm({"operation": "made_up"}, None)              # unknown: never auto-approved


def test_a_write_is_refused_when_writes_are_off_or_the_connector_is_read_only(tmp_path):
    mlflow = ConnectorTool(catalog.get("mlflow"), ServiceConfig(name="mlflow", url="http://127.0.0.1:5000"),
                           Credential(ServiceConfig(name="mlflow"), tmp_path))
    result = asyncio.run(mlflow.run({"operation": "set_tag", "args": {"run_id": "r", "key": "k", "value": "v"}},
                                    None))
    assert not result.ok and "writes are off" in result.output
    stripe = ConnectorTool(catalog.get("stripe"), ServiceConfig(name="stripe", writes=True),
                           Credential(ServiceConfig(name="stripe"), tmp_path))
    assert not asyncio.run(stripe.run({"operation": "refund", "args": {}}, None)).ok


# --------------------------------------------------------------------------- #
# Requests
# --------------------------------------------------------------------------- #

def test_hugging_face_search_without_and_with_a_token(tmp_path, monkeypatch):
    recorder = Recorder([{"id": "a/b", "downloads": 3, "siblings": []}])
    answer, _ = call("huggingface", "search_models", tmp_path, monkeypatch, recorder, secret="",
                     args={"search": "qwen", "limit": 5})
    request = recorder.requests[0]
    assert request.url.host == "huggingface.co" and request.url.path == "/api/models"
    assert dict(request.url.params) == {"direction": "-1", "search": "qwen", "limit": "5"}
    assert "authorization" not in request.headers and answer == [{"id": "a/b", "downloads": 3}]
    _, recorder = call("huggingface", "model", tmp_path, monkeypatch, args={"repo_id": "Qwen/Qwen3-8B"})
    assert recorder.requests[0].url.path == "/api/models/Qwen/Qwen3-8B"
    assert recorder.requests[0].headers["authorization"] == f"Bearer {TOKEN}"


@pytest.mark.parametrize("bad", ["../etc", "a/b/c", "x?y=1", "a#b", "/abs", "a b", "", "."])
def test_path_values_cannot_leave_their_place(bad, tmp_path, monkeypatch):
    recorder = Recorder()
    with pytest.raises(ConnectorError):
        call("huggingface", "model", tmp_path, monkeypatch, recorder, args={"repo_id": bad})
    assert recorder.requests == []


def test_owner_options_fill_the_address_as_plain_names(tmp_path, monkeypatch):
    _, recorder = call("zotero", "search", tmp_path, monkeypatch, options={"library_id": "12345"}, args={"q": "turing"})
    request = recorder.requests[0]
    assert str(request.url).startswith("https://api.zotero.org/users/12345/items?")
    assert request.headers["zotero-api-key"] == TOKEN and request.headers["zotero-api-version"] == "3"
    assert "authorization" not in request.headers
    for shop in ("evil.com@x", "a/b", "x:1"):                     # a shop never brings its own host
        with pytest.raises(ConnectorError, match="plain name"):
            call("shopify", "shop", tmp_path, monkeypatch, options={"shop": shop})


def test_odoo_json2_request(tmp_path, monkeypatch):
    _, recorder = call("odoo", "search_read", tmp_path, monkeypatch, url="https://erp.example.com",
                       options={"database": "prod"},
                       args={"model": "res.partner", "domain": [["is_company", "=", True]], "fields": ["name"]})
    request = recorder.requests[0]
    assert request.method == "POST" and request.url.path == "/json/2/res.partner/search_read"
    assert json.loads(request.content) == {"domain": [["is_company", "=", True]], "fields": ["name"], "limit": 50}
    assert request.headers["x-odoo-database"] == "prod" and request.headers["authorization"] == f"Bearer {TOKEN}"
    _, recorder = call("odoo", "write", tmp_path, monkeypatch, url="https://erp.example.com",
                       args={"model": "res.partner", "ids": [3], "values": {"name": "Ada"}})
    assert recorder.requests[0].url.path == "/json/2/res.partner/write"
    assert json.loads(recorder.requests[0].content) == {"ids": [3], "vals": {"name": "Ada"}}
    assert "x-odoo-database" not in recorder.requests[0].headers


def test_stripe_reads_and_search(tmp_path, monkeypatch):
    recorder = Recorder({"data": [{"id": "cus_1"}], "has_more": False, "object": "search_result"})
    answer, _ = call("stripe", "search", tmp_path, monkeypatch, recorder,
                     args={"object": "customers", "query": "email:'a@b.c'"})
    request = recorder.requests[0]
    assert request.method == "GET" and request.url.path == "/v1/customers/search"
    assert answer == {"data": [{"id": "cus_1"}], "has_more": False, "next_page": None}
    _, recorder = call("stripe", "list", tmp_path, monkeypatch, args={"object": "checkout/sessions", "limit": 3})
    assert recorder.requests[0].url.path == "/v1/checkout/sessions"
    with pytest.raises(ConnectorError, match="one of"):
        call("stripe", "list", tmp_path, monkeypatch, args={"object": "transfers/../../x"})


def test_shopify_sends_the_fixed_query_with_variables(tmp_path, monkeypatch):
    recorder = Recorder({"data": {"products": {"edges": [{"node": {"id": "1"}}]}}})
    answer, _ = call("shopify", "products", tmp_path, monkeypatch, recorder, options={"shop": "my-store"},
                     args={"first": 3, "query": "title:shirt"})
    request = recorder.requests[0]
    assert str(request.url) == "https://my-store.myshopify.com/admin/api/2026-07/graphql.json"
    body = json.loads(request.content)
    assert body == {"query": SHOPIFY_QUERIES["products"], "variables": {"first": 3, "query": "title:shirt"}}
    assert request.headers["x-shopify-access-token"] == TOKEN and answer == {"products": [{"id": "1"}]}
    failing = Recorder({"errors": [{"message": f"bad token {TOKEN}"}]})
    with pytest.raises(ConnectorError) as raised:
        call("shopify", "shop", tmp_path, monkeypatch, failing, options={"shop": "my-store"})
    assert TOKEN not in str(raised.value) and "bad token" in str(raised.value)


def test_hubspot_search_is_a_post_read_and_kaggle_uses_basic_auth(tmp_path, monkeypatch):
    _, recorder = call("hubspot", "search", tmp_path, monkeypatch, args={"object_type": "contacts", "query": "ada"})
    assert recorder.requests[0].method == "POST" and recorder.requests[0].url.path == "/crm/v3/objects/contacts/search"
    _, recorder = call("kaggle", "search_datasets", tmp_path, monkeypatch, account="ada", args={"search": "weather"})
    assert recorder.requests[0].headers["authorization"].startswith("Basic ")
    with pytest.raises(ConnectorError, match="account"):
        call("kaggle", "search_datasets", tmp_path, monkeypatch, args={"search": "weather"})


def test_a_missing_required_secret_says_where_to_save_it(tmp_path, monkeypatch):
    with pytest.raises(ConnectorError, match="CARLEGID_CONNECTOR_FIGMA or data/secrets/connector_figma"):
        call("figma", "me", tmp_path, monkeypatch, secret="")


# --------------------------------------------------------------------------- #
# Answers and failures
# --------------------------------------------------------------------------- #

def test_the_secret_never_appears_in_an_error(tmp_path, monkeypatch):
    with pytest.raises(ConnectorError) as raised:
        call("hubspot", "owners", tmp_path, monkeypatch, Recorder({"echo": TOKEN}, status=500))
    assert TOKEN not in str(raised.value) and "***" in str(raised.value)
    with pytest.raises(ConnectorError) as raised:
        call("hubspot", "owners", tmp_path, monkeypatch, Recorder({}, status=401))
    assert raised.value.kind == "refused" and TOKEN not in str(raised.value)


def test_redirects_are_not_followed(tmp_path, monkeypatch):
    recorder = Recorder(status=302, headers={"location": "https://evil.example.com/steal"}, content=b"")
    with pytest.raises(ConnectorError, match="redirect"):
        call("hubspot", "owners", tmp_path, monkeypatch, recorder)
    assert len(recorder.requests) == 1


def test_a_too_big_answer_is_refused(tmp_path, monkeypatch):
    with pytest.raises(ConnectorError, match="larger than"):
        call("zenodo", "search", tmp_path, monkeypatch, Recorder(content=b"x" * (MAX_BYTES + 1)), args={"q": "x"})


def test_owner_address_is_checked_and_local_addresses_use_a_local_client(tmp_path, monkeypatch):
    with pytest.raises(ConnectorError, match="refused"):
        call("n8n", "workflows", tmp_path, monkeypatch, url="http://user:pw@127.0.0.1:5678")
    clouds = []
    real = RestRunner._client

    def spy(self, cloud):
        clouds.append(cloud)
        return real(self, cloud)

    monkeypatch.setattr(RestRunner, "_client", spy)
    recorder = Recorder({"data": [{"id": "1", "name": "w", "active": True, "nodes": []}]})
    answer, _ = call("n8n", "workflows", tmp_path, monkeypatch, recorder, url="http://127.0.0.1:5678/",
                     args={"active": True})
    assert clouds == [False] and str(recorder.requests[0].url) == "http://127.0.0.1:5678/api/v1/workflows?active=true"
    assert recorder.requests[0].headers["x-n8n-api-key"] == TOKEN and answer == [{"id": "1", "name": "w",
                                                                                  "active": True}]


def test_the_tool_runs_an_operation_and_reports_a_failure(tmp_path, monkeypatch):
    monkeypatch.setenv("CARLEGID_CONNECTOR_ZENODO", TOKEN)
    recorder = Recorder({"hits": {"total": 1, "hits": [{"id": 7, "metadata": {"title": "Data"}, "links": {}}]}})
    service = ServiceConfig(name="zenodo", enabled=True)
    tool = ConnectorTool(catalog.get("zenodo"), service, Credential(service, tmp_path), transport=recorder.transport)
    result = asyncio.run(tool.run({"operation": "search", "args": {"q": "data"}}, None))
    assert result.ok and '"title": "Data"' in result.output and TOKEN not in result.output
    assert recorder.requests[0].headers["authorization"] == f"Bearer {TOKEN}"
    failed = asyncio.run(tool.run({"operation": "nope", "args": {}}, None))
    assert not failed.ok and "unknown operation" in failed.output


# --------------------------------------------------------------------------- #
# Doctor
# --------------------------------------------------------------------------- #

def test_doctor_rows_say_where_each_connector_goes(tmp_path, monkeypatch):
    settings = settings_with(tmp_path, {
        "hubspot": {"enabled": True}, "mlflow": {"enabled": True, "url": "http://127.0.0.1:5000"},
        "salesforce": {"enabled": True, "url": "https://acme.my.salesforce.com"},
        "stripe": {"enabled": True, "writes": True}, "zenodo": {"enabled": False}, "made_up": {"enabled": True}})
    monkeypatch.setenv("CARLEGID_CONNECTOR_SALESFORCE", TOKEN)
    monkeypatch.setenv("CARLEGID_CONNECTOR_STRIPE", TOKEN)
    rows = {name: (level, detail) for name, level, _, detail in hub.connector_rows(settings)}
    assert rows["hubspot"][0] == "warn" and "CARLEGID_CONNECTOR_HUBSPOT" in rows["hubspot"][1]
    assert rows["mlflow"] == ("ok", "ready (read-only)")                       # this computer: not online
    assert rows["salesforce"] == ("ok", "ready (read-only, online)")           # the owner's org on the Internet
    assert "writes: true ignored" in rows["stripe"][1]
    assert rows["made_up"][0] == "warn" and "zenodo" not in rows
    assert "Salesforce" in rows["online"][1] and "MLflow" not in rows["online"][1]
    monkeypatch.setenv("CARLEGID_CONNECTOR_HUBSPOT", TOKEN)
    level, detail = {n: (lv, d) for n, lv, _, d in hub.connector_rows(settings)}["hubspot"]
    assert level == "ok" and "online" in detail and TOKEN not in str(hub.connector_rows(settings))


def test_the_doctor_lists_only_connectors_turned_on(tmp_path):
    from engine.maintenance.doctor_capabilities import connector_checks

    assert connector_checks(SimpleNamespace(settings=settings_with(tmp_path, {}))) == []
    rows = connector_checks(SimpleNamespace(settings=settings_with(tmp_path, {"osf": {"enabled": True}})))
    assert [(row["id"], row["group"], row["status"]) for row in rows[:1]] == [("connector_osf", "connectors", "ok")]
