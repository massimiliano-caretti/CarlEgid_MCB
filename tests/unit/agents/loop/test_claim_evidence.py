"""engine/agents/loop/claim_evidence.py (SG-6): what a tool result shows about a target, with its own line quoted."""

from __future__ import annotations

from types import SimpleNamespace

from engine.agents.loop.claim_evidence import evidence
from engine.tools.framework.base import ToolResult

SYSTEMD = ("Exit code: 3\n--- output ---\n● nginx.service - A high performance web server\n"
           "     Loaded: loaded (/lib/systemd/system/nginx.service; enabled)\n"
           "     Active: inactive (dead) since Thu 2026-12-17 10:02:11 CET; 1 day ago\n")


def _found(name, arguments, result, loop=None):
    return {(item.type, item.target, item.state, item.value) for item in
            evidence(loop or SimpleNamespace(), {"name": name, "arguments": arguments}, result)}


def test_systemd_status_and_is_active():
    found = evidence(SimpleNamespace(), {"name": "run_shell", "arguments": {"command": "systemctl status nginx"}},
                     ToolResult(SYSTEMD))
    assert [(item.target, item.state) for item in found] == [("nginx", "inactive")]
    assert found[0].quote.startswith("Active: inactive (dead)")
    assert _found("run_shell", {"command": "systemctl is-active redis"}, ToolResult("active\n")) == {
        ("service", "redis", "active", "")}


def test_missing_and_present_files_and_line_counts():
    missing = ToolResult.failure("file does not exist: /home/u/report.pdf")
    assert ("path", "/home/u/report.pdf", "absent", "") in _found("read_file", {"path": "/home/u/report.pdf"}, missing)
    read = ToolResult("1\tx\n2\ty\n[lines 1-2 of 2]")
    assert _found("read_file", {"path": "old.log"}, read) == {("path", "old.log", "present", ""),
                                                              ("path", "old.log", "count", "2")}
    assert ("path", "src/app.py", "count", "95") in _found("run_shell", {"command": "wc -l src/app.py"},
                                                           ToolResult("  95 src/app.py"))


def test_git_and_pages():
    ahead = ToolResult("On branch main\nYour branch is ahead of 'origin/main' by 2 commits.")
    assert _found("run_shell", {"command": "git status"}, ahead) == {("branch", "main", "not_pushed", "")}
    curl = ToolResult("curl: (7) Failed to connect to localhost port 8000 after 0 ms: Couldn't connect to server")
    assert ("url", "localhost:8000", "unreachable", "") in _found("run_shell", {"command": "curl localhost:8000"}, curl)
    refused = ToolResult.failure("Connection refused while fetching http://127.0.0.1:5000/")
    assert ("url", "localhost:5000", "unreachable", "") in _found("fetch_webpage", {"url": "http://127.0.0.1:5000/"},
                                                                  refused)


def test_a_failed_receipt_is_evidence_when_receipts_exist():
    receipt = SimpleNamespace(kind="service_restarted", target="nginx", expect={},
                              said=lambda: "restarted the service nginx")
    result = ToolResult.failure("the effect is not there")
    result.receipts = [receipt]
    loop = SimpleNamespace(_receipt_failures=[("run_shell", "service_restarted", "nginx is inactive")])
    found = evidence(loop, {"name": "run_shell", "arguments": {}}, result)
    assert [(item.target, item.state) for item in found] == [("nginx", "inactive")]
    assert "nginx is inactive" in found[0].quote


def test_an_unrelated_result_shows_nothing():
    assert not _found("web_search", {"query": "meteo"}, ToolResult("Sole a Roma, 14 gradi."))
