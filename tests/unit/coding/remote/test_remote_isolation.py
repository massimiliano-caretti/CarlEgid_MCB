"""
The sandbox of a remote workspace's commands (engine/coding/remote/isolation.py, policy.py), over the FAKE ssh
transport (tests/support/remote_ssh.py: the remote scripts run in a local sh; no network, no ssh):

  decision   the local select_backend on the remote host's programs: bubblewrap, firejail, a container whose image is
             there, none (not isolated, said), refused (container backend without one; the WEB button red with
             nothing that can cut the network), off; an approved host call; network only when approved
  prefix     every setting word quoted; the secret variables removed even without isolation
  tools      run_shell carries the sandbox badge with the host, a refusal runs nothing, the turn's text says when a
             command was not isolated; the state of a binding and the Settings route show the probe
  bubblewrap a real run in bubblewrap on this computer standing in for the remote host (skipped where bubblewrap
             cannot isolate): the remote folder writable, HOME hidden, no network, the secrets gone
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.coding.remote import isolation
from engine.coding.remote.isolation import BWRAP, CONTAINER, FIREJAIL, HOST, NONE, OFF, REFUSED, Choice, HostTools
from tests.support.remote_ssh import LocalShellTransport, install, trust


def _agent(**values):
    base = {"sandbox": "task", "sandbox_backend": "bubblewrap", "sandbox_container": "auto",
            "sandbox_container_engine": "auto", "sandbox_container_image": "docker.io/library/python:3.12-slim"}
    return SimpleNamespace(**{**base, **values})


def _tools(found=(), works=(), images=()):
    return HostTools(tuple(found), tuple(works), tuple(images), "docker.io/library/python:3.12-slim", 1.0)


# --------------------------------------------------------------------------- #
# The decision
# --------------------------------------------------------------------------- #

def test_the_decision_follows_the_local_backend_rules_on_the_hosts_programs():
    everything = _tools(("bwrap", "firejail", "podman", "docker"), (BWRAP, FIREJAIL), ("docker",))
    assert isolation.choose(_agent(), everything).kind == BWRAP
    assert isolation.choose(_agent(), _tools(("firejail",), (FIREJAIL,))).kind == FIREJAIL
    assert isolation.choose(_agent(), _tools(("bwrap",))).kind == NONE             # found but cannot isolate there
    fallback = isolation.choose(_agent(), _tools(("docker",), (), ("docker",)))
    assert fallback == Choice(CONTAINER, "docker", "docker.io/library/python:3.12-slim")
    assert isolation.choose(_agent(sandbox_container="off"), _tools(("docker",), (), ("docker",))).kind == NONE
    # backend container: a container or nothing at all, never a silent run without one
    assert isolation.choose(_agent(sandbox_backend="container"), everything).runtime == "docker"
    refused = isolation.choose(_agent(sandbox_backend="container"), _tools(("bwrap",), (BWRAP,)))
    assert refused.kind == REFUSED and "has no Podman or Docker" in refused.reason
    missing = isolation.choose(_agent(sandbox_backend="container"), _tools(("podman",)))
    assert missing.kind == REFUSED and "does not have the image" in missing.reason
    # auto: no runtime = not isolated (as locally), a runtime without the image = refused (never pulled)
    assert isolation.choose(_agent(sandbox_backend="auto"), _tools()).kind == NONE
    assert isolation.choose(_agent(sandbox_backend="auto"), _tools(("podman",))).kind == REFUSED
    podman_only = _agent(sandbox_container_engine="podman")
    assert isolation.choose(podman_only, _tools(("docker",), (), ("docker",))).kind == NONE
    assert isolation.choose(_agent(sandbox="off"), everything).kind == OFF


def test_a_run_is_refused_when_nothing_can_cut_the_network_while_the_web_button_is_red():
    nothing, wrap = _tools(), _tools(("bwrap",), (BWRAP,))
    assert isolation.for_run(Choice(NONE), nothing, blocked=False) == Choice(NONE)
    blocked = isolation.for_run(Choice(NONE), nothing, blocked=True)
    assert blocked.kind == REFUSED and "WEB button" in blocked.reason
    assert isolation.for_run(Choice(OFF), wrap, blocked=True).kind == "offline"       # files as they are, no network
    assert isolation.for_run(Choice(OFF), nothing, blocked=True).kind == REFUSED
    assert isolation.for_run(Choice(BWRAP), wrap, blocked=True) == Choice(BWRAP)      # isolated: network off anyway
    assert isolation.for_run(Choice(BWRAP), wrap, blocked=False, needs_host=True) == Choice(HOST)
    assert isolation.for_run(Choice(REFUSED, reason="x"), nothing, blocked=False, needs_host=True) == Choice(HOST)


def test_the_prefix_quotes_every_setting_word_and_drops_the_secret_variables():
    hostile = "img; touch /tmp/pwned"
    text = isolation.prefix(Choice(CONTAINER, "podman", hostile), network=False, name="carlegid-run-1")
    assert "'img; touch /tmp/pwned'" in text and "--network none" in text and "--pull never" in text
    assert "--userns keep-id" in text and "$R:$R" in text and "-w \"$p\"" in text
    assert "--user" in isolation.prefix(Choice(CONTAINER, "docker", "img"), network=True)
    assert "--network" not in isolation.prefix(Choice(CONTAINER, "docker", "img"), network=True)
    wrap = isolation.prefix(Choice(BWRAP), network=False)
    assert "--unshare-net" in wrap and "--bind \"$R\" \"$R\"" in wrap and "--tmpfs \"$HOME\"" in wrap
    assert "--unshare-net" not in isolation.prefix(Choice(BWRAP), network=True)
    assert "--net=none" in isolation.prefix(Choice(FIREJAIL), network=False)
    assert isolation.unset_secrets() in isolation.prefix(Choice(NONE), network=False)
    assert isolation.unset_secrets() not in isolation.prefix(Choice(OFF), network=True, task_profile=False)


def test_the_probe_is_one_script_parsed_once_per_host_and_its_failure_is_kept(tmp_path):
    from engine.coding.remote.address import RemoteAddress
    from engine.coding.remote.transport import RemoteTransportError

    parsed = isolation.parse_probe("found=bwrap\nfound=podman\nworks=bubblewrap\nimage=podman\nimage=evil\n", "img")
    assert parsed.found == ("bwrap", "podman") and parsed.works == (BWRAP,) and parsed.images == ("podman",)
    address = RemoteAddress("build", str(tmp_path), "max")
    transport = LocalShellTransport(address)
    agent = _agent(sandbox_container_image="no-such-image-for-carlegid-tests:0")
    saved = isolation._CACHE
    isolation._CACHE = isolation._Cache()
    try:
        first = asyncio.run(isolation.host_tools(transport, address, agent))
        asyncio.run(isolation.host_tools(transport, address, agent))
        assert len(transport.scripts) == 1 and isolation.cached(address, agent) == first     # once per host
        assert set(first.found) <= {"bwrap", "firejail", "podman", "docker"} and first.images == ()
        transport.host_key_failure = "SSH refused: the server's host key is not known"
        with pytest.raises(RemoteTransportError):
            asyncio.run(isolation.host_tools(transport, address, agent, refresh=True))
        assert "host key" in isolation.cached_error(address)
    finally:
        isolation._CACHE = saved


# --------------------------------------------------------------------------- #
# The tools
# --------------------------------------------------------------------------- #

def _bound(services, settings, tmp_path, monkeypatch, tools):
    from engine.coding.remote import binding
    from engine.tools.framework.base import ToolContext

    install(monkeypatch, settings, tmp_path, tools=tools)
    trust(settings)
    root = tmp_path / "remote" / "project"
    root.mkdir(parents=True)
    conversation = services.conversations.create_conversation(user_id="owner")
    state = asyncio.run(binding.bind(services, conversation, f"max@build:{root}"))      # the host:/path form
    conversation = services.conversations.get_conversation(conversation["id"])
    workspace = binding.workspace_for(services, conversation)

    async def emit(event):
        pass

    context = ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit,
                          interactive=False, remote=workspace)       # a dialog would refuse, never wait
    return SimpleNamespace(root=root, state=state, context=context, workspace=workspace)


def _shell(services, bound, **arguments):
    from engine.coding.remote.tools import swap

    tool = swap(services.tools.get("run_shell"), bound.context)
    return asyncio.run(tool.run(arguments, bound.context))


def test_run_shell_without_isolation_runs_says_so_and_drops_the_secrets(services, isolated_settings, tmp_path,
                                                                         monkeypatch):
    bound = _bound(services, isolated_settings, tmp_path, monkeypatch, _tools())
    assert bound.state["url"].endswith(str(bound.root)) and bound.state["isolation"]["kind"] == NONE
    monkeypatch.setenv("CARLEGID_TEST_API_TOKEN", "do-not-leak")
    result = _shell(services, bound, command="echo token=${CARLEGID_TEST_API_TOKEN:-gone}")
    assert result.ok and "token=gone" in result.output and "ran without isolation" in result.output
    card = result.cards[-1]
    assert card["kind"] == "sandbox" and card["runs"] == [{"kind": "host", "network": "off", "remote": "max@build"}]


def test_a_refused_sandbox_runs_nothing_and_says_why(services, isolated_settings, tmp_path, monkeypatch):
    isolated_settings.agent.sandbox_backend = "container"
    bound = _bound(services, isolated_settings, tmp_path, monkeypatch, _tools(("bwrap",), (BWRAP,)))
    assert bound.state["isolation"]["kind"] == REFUSED
    result = _shell(services, bound, command="touch made.txt")
    assert not result.ok and "Nothing ran" in result.output and not (bound.root / "made.txt").exists()
    assert result.cards[-1]["runs"][0]["kind"] == "refused"
    isolated_settings.agent.sandbox_backend = "bubblewrap"
    from engine.core.platform import net_block

    monkeypatch.setattr(net_block, "blocked_for", lambda user_id: True)
    bound.workspace.transport.scripts.clear()
    monkeypatch.setattr(isolation, "host_tools", _fixed(_tools()))
    blocked = _shell(services, bound, command="touch made.txt")
    assert not blocked.ok and "WEB button" in blocked.output and not (bound.root / "made.txt").exists()


def _fixed(tools):
    async def host_tools(transport, address, agent, refresh=False):
        return tools
    return host_tools


def test_the_network_is_on_only_when_the_call_was_approved_with_it(services, isolated_settings, tmp_path, monkeypatch):
    from engine.coding.remote import policy

    bound = _bound(services, isolated_settings, tmp_path, monkeypatch, _tools(("bwrap",), (BWRAP,)))
    plan = asyncio.run(policy.plan_for(bound.workspace, bound.context, "run_shell", {"command": "pip download x"}))
    assert plan.choice.kind == BWRAP and plan.network is False and "--unshare-net" in plan.prefix()
    approved = SimpleNamespace(impact=SimpleNamespace(network=True, needs_host=lambda: False))
    monkeypatch.setattr(services.permissions, "take_approval", lambda *args: approved)
    plan = asyncio.run(policy.plan_for(bound.workspace, bound.context, "run_shell", {"command": "pip download x"}))
    assert plan.network is True and "--unshare-net" not in plan.prefix() and plan.card()["network"] == "on"
    host = SimpleNamespace(impact=SimpleNamespace(network=False, needs_host=lambda: True))
    monkeypatch.setattr(services.permissions, "take_approval", lambda *args: host)
    plan = asyncio.run(policy.plan_for(bound.workspace, bound.context, "run_shell", {"command": "git push"}))
    assert plan.choice.kind == HOST and plan.network and "as approved" in plan.note()


def test_the_settings_route_shows_and_probes_the_allowed_hosts(services, isolated_settings, tmp_path, monkeypatch):
    from fastapi import HTTPException

    from engine.api.routes.chat import remote_workspace as routes

    install(monkeypatch, isolated_settings, tmp_path, tools=_tools(("firejail",), (FIREJAIL,)))
    rows = asyncio.run(routes.list_hosts(services=services))["hosts"]
    assert {row["name"]: row["isolation"]["kind"] for row in rows if row["allowed"]} == {
        "max@build": "unknown", "max@other": "unknown"}                   # nothing contacted to list them
    checked = asyncio.run(routes.check_isolation(routes.IsolationBody(host="max@build"), services=services))
    assert checked["isolation"]["kind"] == FIREJAIL
    with pytest.raises(HTTPException) as refused:
        asyncio.run(routes.check_isolation(routes.IsolationBody(host="stranger"), services=services))
    assert refused.value.status_code == 403


# --------------------------------------------------------------------------- #
# A real bubblewrap run (this computer stands in for the remote host)
# --------------------------------------------------------------------------- #

def test_a_real_bubblewrap_run_writes_only_the_remote_folder_without_network(tmp_path, monkeypatch):
    from engine.coding.remote.address import RemoteAddress
    from engine.coding.remote.workspace import RemoteWorkspace

    root = tmp_path / "project"
    root.mkdir()
    address = RemoteAddress("build", str(root), "max")
    transport = LocalShellTransport(address)
    probe = asyncio.run(transport.run(isolation.probe_script("no-such-image:0"), timeout=60))
    if BWRAP not in isolation.parse_probe(probe.text(), "no-such-image:0").works:
        pytest.skip("bubblewrap cannot isolate on this computer")
    monkeypatch.setenv("CARLEGID_TEST_API_TOKEN", "do-not-leak")
    outside = tmp_path / "outside.txt"
    workspace = RemoteWorkspace("chat", address, transport, SimpleNamespace(connect_timeout_s=15, output_bytes=200_000))
    command = (f"echo ok > inside.txt; echo no > {outside} 2>/dev/null; "
               "python3 -c 'import socket; print(sorted(n for _, n in socket.if_nameindex()))'; "
               "echo token=${CARLEGID_TEST_API_TOKEN:-gone}; ls -A \"$HOME\" | grep -c ssh || true")
    result, _ = asyncio.run(workspace.run(command, str(root), 60, isolation.prefix(Choice(BWRAP), network=False)))
    text = result.text()
    assert (root / "inside.txt").read_text() == "ok\n" and not outside.exists()
    assert "['lo']" in text and "token=gone" in text and text.strip().endswith("0")
