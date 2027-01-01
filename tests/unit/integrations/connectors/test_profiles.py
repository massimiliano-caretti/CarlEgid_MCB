"""
Named profiles of the S3 connector (engine/integrations/connectors/profiles.py), offline: each profile reaches its
own endpoint signed with its own key, the model chooses among the configured names only, a profile that does not
trust its reads asks every time while a trusted one follows the tool's auto policy, a connector without profiles
keeps its schema, and the doctor names each profile's missing secret.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx

from engine.integrations.connectors import catalog, hub, profiles
from engine.integrations.connectors.config import Credential, ServiceConfig
from engine.integrations.connectors.tool import ConnectorTool

AWS_SECRET = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"
MINIO_SECRET = "minio-secret-key-for-carlegid-tests"
XML = "<ListAllMyBucketsResult><Buckets></Buckets></ListAllMyBucketsResult>"
OPTIONS = {"default_profile": "aws", "profiles": {
    "aws": {"provider": "aws", "region": "eu-west-1", "account": "AKIAAWSPROFILE"},
    "minio": {"provider": "custom", "endpoint": "http://127.0.0.1:9000", "account": "carlegid",
              "permission": "auto", "style": "path"}}}


def s3_tool(tmp_path, monkeypatch, requests, options=OPTIONS, permission="ask") -> ConnectorTool:
    monkeypatch.setenv("CARLEGID_CONNECTOR_S3_AWS", AWS_SECRET)
    monkeypatch.setenv("CARLEGID_CONNECTOR_S3_MINIO", MINIO_SECRET)
    monkeypatch.delenv("CARLEGID_CONNECTOR_S3", raising=False)
    config = ServiceConfig(name="s3", enabled=True, permission=permission, options=options)

    def answer(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, text=XML)

    return ConnectorTool(catalog.get("s3"), config, Credential(config, tmp_path),
                         transport=httpx.MockTransport(answer))


def run(tool, operation, **args):
    return asyncio.run(tool.run({"operation": operation, "args": args}, None))


def test_each_profile_reaches_its_own_store_with_its_own_key(tmp_path, monkeypatch):
    requests: list[httpx.Request] = []
    tool = s3_tool(tmp_path, monkeypatch, requests)
    assert run(tool, "buckets").ok and run(tool, "buckets", profile="minio").ok
    aws, minio = requests
    assert str(aws.url) == "https://s3.eu-west-1.amazonaws.com/"
    assert "Credential=AKIAAWSPROFILE/" in aws.headers["authorization"]
    assert str(minio.url) == "http://127.0.0.1:9000/" and "Credential=carlegid/" in minio.headers["authorization"]
    assert tool.profiles["minio"].env_var == "CARLEGID_CONNECTOR_S3_MINIO"


def test_the_model_chooses_among_the_configured_profiles_only(tmp_path, monkeypatch):
    requests: list[httpx.Request] = []
    tool = s3_tool(tmp_path, monkeypatch, requests)
    profile = tool.operations["buckets"].args["properties"]["profile"]
    assert profile["enum"] == ["aws", "minio"] and "profile" not in tool.operations["buckets"].args.get("required", [])
    result = run(tool, "buckets", profile="other")
    assert not result.ok and "unknown profile" in result.output and requests == []
    assert "(profile minio)" in tool.permission_summary({"operation": "buckets", "args": {"profile": "minio"}})


def test_trusted_reads_stay_per_profile(tmp_path, monkeypatch):
    tool = s3_tool(tmp_path, monkeypatch, [])
    assert tool.policy == "auto"                                   # one profile (minio) trusts its reads
    ask = {"operation": "buckets", "args": {"profile": "aws"}}
    assert tool.always_confirm(ask, None) and tool.always_confirm({"operation": "buckets", "args": {}}, None)
    assert not tool.always_confirm({"operation": "buckets", "args": {"profile": "minio"}}, None)
    untrusted = {name: {**values, "permission": "ask"} for name, values in OPTIONS["profiles"].items()}
    tool = s3_tool(tmp_path, monkeypatch, [], options={"profiles": untrusted})
    assert tool.policy == "ask" and not tool.always_confirm(ask, None)       # the tool's own ask covers it
    assert tool.status()["profiles"]["minio"] == {"permission": "ask", "secret": "env"}


def test_a_connector_without_profiles_keeps_its_schema(tmp_path, monkeypatch):
    config = ServiceConfig(name="s3", enabled=True, options={"region": "eu-west-1"})
    tool = ConnectorTool(catalog.get("s3"), config, Credential(config, tmp_path))
    assert tool.profiles == {} and tool.policy == "ask"
    assert all("profile" not in spec.args["properties"] for spec in tool.operations.values())
    assert "profiles" not in tool.status()


def test_the_settings_checks_name_each_profile(tmp_path, monkeypatch):
    for name in ("S3", "S3_AWS", "S3_MINIO"):
        monkeypatch.delenv(f"CARLEGID_CONNECTOR_{name}", raising=False)
    bad = ServiceConfig(name="s3", enabled=True, options={"profiles": {"Bad Name": {}, "r2": {"provider": "r2"}},
                                                          "default_profile": "nope"})
    problem = hub.problem_of(bad)
    assert "'Bad Name'" in problem and "default_profile 'nope'" in problem
    assert "profile r2: no options.account_id" in hub.problem_of(
        ServiceConfig(name="s3", enabled=True, options={"profiles": {"r2": {"provider": "r2"}}}))
    assert profiles.profiles(ServiceConfig(name="todoist", options={"profiles": {"a": {}}})) == {}
    settings = SimpleNamespace(integrations={"connectors": {"services": {"s3": {"enabled": True,
                                                                                "options": OPTIONS}}}},
                               paths=SimpleNamespace(data_dir=tmp_path))
    rows = {name: (level, detail) for name, level, _, detail in hub.connector_rows(settings)}
    assert "CARLEGID_CONNECTOR_S3_AWS" in rows["s3"][1] and "CARLEGID_CONNECTOR_S3_MINIO" in rows["s3"][1]
    monkeypatch.setenv("CARLEGID_CONNECTOR_S3_AWS", AWS_SECRET)
    monkeypatch.setenv("CARLEGID_CONNECTOR_S3_MINIO", MINIO_SECRET)
    rows = {name: (level, detail) for name, level, _, detail in hub.connector_rows(settings)}
    assert rows["s3"] == ("ok", "ready (read-only, online, profiles: aws, minio (trusted reads))")


def test_a_save_from_the_panel_keeps_the_profiles_of_settings_yaml(tmp_path):
    from engine.integrations.connectors import panel, saved

    yaml = {**OPTIONS, "style": "path", "region": "eu-west-1"}         # style: not in the panel's form
    settings = SimpleNamespace(integrations={"connectors": {"services": {"s3": {"options": dict(yaml)}}}},
                               paths=SimpleNamespace(data_dir=tmp_path))
    saved.save(settings, "s3", {"enabled": True, "options": {"default_profile": "minio", "provider": "aws",
                                                             "profiles": "{'aws': {}} as text"}})
    options = settings.integrations["connectors"]["services"]["s3"]["options"]
    assert options["profiles"] == OPTIONS["profiles"] and options["default_profile"] == "minio"
    assert options["style"] == "path" and "region" not in options      # region is the form's: cleared there
    restarted = SimpleNamespace(integrations={"connectors": {"services": {"s3": {"options": dict(OPTIONS)}}}},
                                paths=SimpleNamespace(data_dir=tmp_path))
    assert saved.load_saved(restarted) == 1
    assert restarted.integrations["connectors"]["services"]["s3"]["options"]["profiles"] == OPTIONS["profiles"]
    view = panel.one(restarted, SimpleNamespace(get=lambda name: None), "s3")
    assert "profiles" not in view["options"] and view["options"]["default_profile"] == "minio"
    minio = view["profiles"]["minio"]
    assert minio["permission"] == "auto" and minio["secret_env"] == "CARLEGID_CONNECTOR_S3_MINIO"
