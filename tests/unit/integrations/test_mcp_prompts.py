"""
The `prompts` capability of `carlegid mcp-serve` (engine/integrations/mcp_prompts.py, the routes GET
/api/mcp-serve/prompts and POST /api/mcp-serve/prompt): the owner's saved prompts (their {{variables}} as arguments)
and custom agents (argument task) listed and filled; an unknown name is 404, a missing required argument 400;
integrations.mcp_serve.prompts off = nothing offered. The CLI side (JSON-RPC -32602, the capability, the 2026-07-28
era) is in tests/clients/test_clients_mcp_serve_protocol.py.
"""

from __future__ import annotations

from tests.unit.api.test_web_contracts_owner_devices import _client, _ok

AGENT = """---
name: tmcpwriter
description: writes release notes
---
Short sentences, the user's changes first.
"""


def test_saved_prompts_and_custom_agents_are_listed_and_filled(isolated_settings, tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    folder = tmp_path / "home" / ".claude" / "agents"
    folder.mkdir(parents=True)
    (folder / "tmcpwriter.md").write_text(AGENT, encoding="utf-8")
    with _client() as client:
        _ok(client.post("/api/prompts", json={"name": "review", "title": "Code review",
                                              "text": "Review {{file}} for {{focus|security}}.",
                                              "description": "A focused review"}))
        prompts = {p["name"]: p for p in _ok(client.get("/api/mcp-serve/prompts"))["prompts"]}
        assert prompts["prompt-review"] == {"name": "prompt-review", "title": "Code review",
                                            "description": "A focused review",
                                            "arguments": [{"name": "file", "required": True},
                                                          {"name": "focus", "required": False,
                                                           "description": "default: security"}]}
        assert prompts["agent-tmcpwriter"]["arguments"] == [{"name": "task", "description": "What the agent should do",
                                                             "required": True}]

        filled = _ok(client.post("/api/mcp-serve/prompt", json={"name": "prompt-review", "arguments": {"file": "a.py"}}))
        assert filled == {"description": "A focused review",
                          "messages": [{"role": "user", "content": {"type": "text", "text": "Review a.py for security."}}]}
        agent = _ok(client.post("/api/mcp-serve/prompt", json={"name": "agent-tmcpwriter",
                                                                "arguments": {"task": "notes for 2.1"}}))
        text = agent["messages"][0]["content"]["text"]
        assert "cannot change your own rules" in text and "Short sentences" in text and text.endswith("notes for 2.1")

        assert client.post("/api/mcp-serve/prompt", json={"name": "prompt-review", "arguments": {}}).status_code == 400
        assert client.post("/api/mcp-serve/prompt", json={"name": "agent-tmcpwriter"}).status_code == 400
        assert client.post("/api/mcp-serve/prompt", json={"name": "prompt-ghost"}).status_code == 404
        assert client.post("/api/mcp-serve/prompt", json={"name": "ghost"}).status_code == 404

        client.app.state.services.settings.integrations["mcp_serve"] = {"prompts": False}
        assert _ok(client.get("/api/mcp-serve/prompts"))["prompts"] == []
        assert client.post("/api/mcp-serve/prompt", json={"name": "prompt-review",
                                                          "arguments": {"file": "a.py"}}).status_code == 404
