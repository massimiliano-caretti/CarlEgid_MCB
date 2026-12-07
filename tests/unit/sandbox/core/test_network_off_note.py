"""
A sandbox run without network that fails on an unreachable host says why (engine/sandbox/core/runner.py).

Live 2026-11-17 (chat 00000000): ultralytics tried to download yolov8n-face.pt inside run_python, whose network is off
by default; 'Temporary failure in name resolution' came back with no word on the sandbox, and the model concluded that
the Internet was blocked (the user had just unblocked it) and rewrote the detector without the model.
"""

from engine.sandbox.core.plan import SandboxPlan
from engine.sandbox.core.runner import NETWORK_OFF_NOTE, SandboxRun

DNS = ("HTTPSConnectionPool(host='api.github.com', port=443): Max retries exceeded (Caused by NameResolutionError("
       "\"Failed to resolve 'api.github.com' ([Errno -3] Temporary failure in name resolution)\"))")


def test_a_failed_offline_run_that_could_not_resolve_a_host_names_the_sandbox_network():
    offline = SandboxPlan("task", "session", False, False, True, None)
    note = SandboxRun(1, DNS, offline).note()
    assert NETWORK_OFF_NOTE in note and note.startswith("[sandbox task, network off: ")
    assert "network=true and network_reason" in note


def test_no_note_when_the_network_was_on_limited_or_the_run_succeeded():
    online = SandboxPlan("task", "session", True, False, True, None)
    limited = SandboxPlan("task", "session", False, False, True, None, limited_hosts=("pypi.org",),
                          limited_enforced=True)
    offline = SandboxPlan("task", "session", False, False, True, None)
    assert NETWORK_OFF_NOTE not in SandboxRun(1, DNS, online).note()
    assert NETWORK_OFF_NOTE not in SandboxRun(1, DNS, limited).note()
    assert SandboxRun(0, DNS, offline).note() == ""                    # a warning in a run that worked: nothing
    assert SandboxRun(1, "ZeroDivisionError", offline).note() == ""


def test_a_run_offline_because_of_the_web_button_says_so_not_network_true():
    """F150 live 2026-12-01: with the WEB button red, curl was told to repeat with network=true (it cannot help)."""
    from engine.sandbox.core.plan import NET_BLOCKED_NOTE, NET_BLOCKED_REASON

    blocked = SandboxPlan("task", "session", False, False, True, None, network_reason=NET_BLOCKED_REASON)
    note = SandboxRun(6, "curl: (6) Could not resolve host: example.com", blocked).note()
    assert NET_BLOCKED_NOTE in note and "WEB button" in note and NETWORK_OFF_NOTE not in note
    assert "network=true and network_reason" not in note
