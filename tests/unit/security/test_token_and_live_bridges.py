"""
Security review gap #7 and OWN-4 (2026-11-28): a session token in the address is accepted only for a request that
reads (GET / HEAD) or opens a WebSocket, never for one that changes something; the live bridges into Blender and
FreeCAD are built with permission ask and always_ask, and their tools ask on every call (no "always allow").
"""

from __future__ import annotations

from types import SimpleNamespace

from engine.api.dependencies import session_token
from engine.integrations.mcp_catalog import CATALOG, build_config


def _request(method: str | None, query: dict, headers: dict | None = None, kind: str = "http"):
    scope = {"type": kind, **({"method": method} if method else {})}
    return SimpleNamespace(scope=scope, query_params=query, headers=headers or {})


def test_a_token_in_the_address_only_reads():
    assert session_token(_request("GET", {"token": "t"})) == "t"
    assert session_token(_request("HEAD", {"token": "t"})) == "t"
    assert session_token(_request(None, {"token": "t"}, kind="websocket")) == "t"
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        assert session_token(_request(method, {"token": "t"})) is None, method
    assert session_token(_request("POST", {}, {"authorization": "Bearer b"})) == "b"     # the header always counts


def test_the_live_bridges_ask_every_time():
    ids = {entry["id"] for entry in CATALOG}
    assert {"blender", "freecad"} <= ids
    for template in ("blender", "freecad"):
        config = build_config(template, {}, permission="auto")
        assert config["permission"] == "ask" and config["always_ask"] is True, template
        entry = next(e for e in CATALOG if e["id"] == template)
        assert any("@" in arg for arg in entry["args"]), "the package version is pinned"

    import mcp.types as types

    from engine.integrations.mcp_remote_tool import McpTool
    connection = SimpleNamespace(name="blender", config=build_config("blender", {}), options={}, session=None)
    tool = McpTool(connection, types.Tool(name="execute_code", description="Runs Python in Blender.",
                                          input_schema={"type": "object"}))
    plan = tool.permission_plan({"code": "print(1)"}, None)
    assert plan is not None and plan.always_ask
