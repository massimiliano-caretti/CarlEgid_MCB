"""
SR26-22: the sandbox's effective self-test (engine/sandbox/core/self_test.py). The probe's output read per check on
fabricated outputs (each way a protection can fail), the overall state per case (working, degraded, unsupported,
unknown, off), the bound (a probe that hangs is cut and reads unknown), the cache (stale after a change of the
sandbox settings, never re-run by a read), and one real run through the very prefix a tool call gets when this
computer's bubblewrap works.
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.sandbox.core import container, self_test

GOOD = """@@net
Inter-|   Receive
 face |bytes
    lo:       0       0
@@seccomp
Seccomp:\t2
@@home
miniforge3
.cache
@@resolver /run/systemd/resolve
@@resolver /run/dbus
@@end
"""


def _agent(**values):
    base = {"sandbox": "task", "sandbox_backend": "bubblewrap", "sandbox_container": "auto", "sandbox_seccomp": True}
    return SimpleNamespace(**{**base, **values})


def test_a_clean_probe_is_working():
    checks = self_test.judge(GOOD, {"miniforge3", ".cache"}, True)
    assert {name: item["state"] for name, item in checks.items()} == {
        "network": "pass", "seccomp": "pass", "home": "pass", "resolver": "pass", "ipc": "pass"}
    assert self_test.overall(checks) == self_test.UNKNOWN              # the network-on probe's check is missing
    checks["abstract"] = self_test.judge_abstract("refused 1", {"state": "on", "detail": "Landlock ABI 8"})
    assert self_test.overall(checks) == self_test.WORKING


@pytest.mark.parametrize("change, check", [
    (lambda text: text.replace("    lo:", "  eth0:       1       1\n    lo:"), "network"),
    (lambda text: text.replace("Seccomp:\t2", "Seccomp:\t0"), "seccomp"),
    (lambda text: text.replace(".cache\n", ".cache\n.ssh\n"), "home"),
    (lambda text: text.replace("@@resolver /run/dbus\n", "@@resolver /run/dbus\nsystem_bus_socket\n"), "resolver"),
    (lambda text: text.replace("@@end", "@@socket /run/docker.sock\nvisible\n@@end"), "ipc"),
])
def test_each_protection_that_does_not_hold_degrades_the_sandbox(change, check):
    checks = self_test.judge(change(GOOD), {"miniforge3", ".cache"}, True)
    assert checks[check]["state"] == "fail"
    assert [name for name, item in checks.items() if item["state"] != "pass"] == [check]
    assert self_test.overall(checks) == self_test.DEGRADED


def test_seccomp_switched_off_is_off_and_degraded_and_unreadable_is_unknown():
    off = self_test.judge(GOOD, {"miniforge3", ".cache"}, False)
    assert off["seccomp"]["state"] == "off" and self_test.overall(off) == self_test.DEGRADED
    unreadable = GOOD.replace("Seccomp:\t2", "@@unreadable").replace(".cache\n", "@@unreadable\n")
    checks = self_test.judge(unreadable, {"miniforge3", ".cache"}, True)
    assert checks["seccomp"]["state"] == "unknown" and checks["home"]["state"] == "unknown"
    assert self_test.overall(checks) == self_test.UNKNOWN
    cut = self_test.judge(GOOD.split("@@resolver")[0], {"miniforge3", ".cache"}, True)
    assert cut["resolver"]["state"] == "unknown" and self_test.overall(cut) == self_test.UNKNOWN


def test_the_allowed_home_names_come_from_the_binds_of_either_backend():
    home = Path("/home/u")
    bwrap = ["bwrap", "--ro-bind", "/", "/", "--tmpfs", "/home/u", "--ro-bind", "/home/u/miniforge3", "/home/u/miniforge3",
             "--bind", "/home/u/.cache/pip", "/home/u/.cache/pip", "--bind", "/tmp/w", "/tmp/w"]
    assert self_test.allowed_home_names(bwrap, home) == {"miniforge3", ".cache"}
    podman = ["podman", "run", "-v", "/home/u/.npm/_cacache:/home/u/.npm/_cacache", "-v", "/srv/p:/srv/p:ro", "image"]
    assert self_test.allowed_home_names(podman, home) == {".npm"}


def test_off_and_unsupported_need_no_probe(monkeypatch):
    self_test.forget()
    ran = []
    monkeypatch.setattr(self_test, "_probe", lambda *args: ran.append(args) or {})
    assert self_test.run(_agent(sandbox="off"))["state"] == self_test.OFF
    monkeypatch.setattr(container, "select_backend", lambda agent: (container.USE_NONE, ""))
    result = self_test.run(_agent())
    assert result["state"] == self_test.UNSUPPORTED and result["reason"].startswith("no_isolation")
    monkeypatch.setattr(container, "select_backend", lambda agent: (container.USE_REFUSED, "not ready"))
    assert self_test.run(_agent())["reason"] == "backend_refused" and ran == []


@pytest.mark.parametrize("failure, reason", [
    (subprocess.TimeoutExpired(["bwrap"], 1), "timeout"),
    (OSError("no such file"), "error:OSError"),
])
def test_a_probe_that_hangs_or_cannot_start_is_unknown(monkeypatch, failure, reason):
    from engine.sandbox.core import mounts

    monkeypatch.setattr(container, "select_backend", lambda agent: (container.USE_BUBBLEWRAP, ""))
    monkeypatch.setattr(mounts, "sandbox_prefix", lambda *args, **kwargs: ["bwrap", "--unshare-net"])

    def run(*args, **kwargs):
        assert kwargs["timeout"] == 0.5                        # the bound is passed down
        raise failure
    monkeypatch.setattr(self_test.subprocess, "run", run)
    result = self_test.run(_agent(), timeout_s=0.5)
    assert result["state"] == self_test.UNKNOWN and result["reason"] == reason and result["checks"] == {}


def test_a_probe_that_fails_or_says_nothing_is_unknown(monkeypatch):
    from engine.sandbox.core import mounts

    monkeypatch.setattr(container, "select_backend", lambda agent: (container.USE_BUBBLEWRAP, ""))
    monkeypatch.setattr(mounts, "sandbox_prefix", lambda *args, **kwargs: ["bwrap"])
    monkeypatch.setattr(self_test.subprocess, "run",
                        lambda *args, **kwargs: subprocess.CompletedProcess(args, 1, b"bwrap: oops", b""))
    assert self_test.run(_agent())["reason"] == "exit:1"
    monkeypatch.setattr(mounts, "sandbox_prefix", lambda *args, **kwargs: [])
    assert self_test.run(_agent())["state"] == self_test.UNSUPPORTED


def test_the_cached_result_turns_stale_after_a_settings_change_and_reads_never_probe(monkeypatch):
    self_test.forget()
    assert self_test.cached(_agent()) is None
    self_test.run(_agent(sandbox="off"))
    calls = []
    monkeypatch.setattr(self_test, "run", lambda *args, **kwargs: calls.append(1))
    assert self_test.cached(_agent(sandbox="off"))["stale"] is False
    assert self_test.cached(_agent())["stale"] is True                  # the profile changed since
    assert self_test.cached(_agent(sandbox="off", sandbox_seccomp=False))["stale"] is True
    assert calls == []


def test_the_real_sandbox_holds_here(isolated_settings):
    """Through the very prefix of a tool call, when this computer's bubblewrap works (else: skipped)."""
    from engine.sandbox.core.detection import bwrap_works

    if not bwrap_works():
        pytest.skip("bubblewrap does not work on this computer")
    self_test.forget()
    started = time.monotonic()
    result = self_test.run(isolated_settings.agent)
    assert time.monotonic() - started < self_test.TIMEOUT_S
    assert result["backend"] == "bubblewrap" and set(result["checks"]) == set(self_test.CHECKS)
    assert result["checks"]["network"]["state"] == "pass" and result["checks"]["home"]["state"] == "pass"
    assert result["checks"]["resolver"]["state"] == "pass"
    assert result["state"] in (self_test.WORKING, self_test.DEGRADED)    # seccomp: off on an unknown processor
    assert self_test.cached(isolated_settings.agent)["stale"] is False
