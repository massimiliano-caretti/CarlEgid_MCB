"""
Settings control of the "limited" sandbox network (engine/sandbox/network/settings.py, engine/api/routes/system/sandbox_network.py,
interface/js/components/sandbox_network_settings.js):

  - host validation: names, URLs reduced to their host, *.domain wildcards; refused: LAN / loopback / link-local IPs,
    localhost, single-label and local-only names, other wildcards, paths and CIDR ranges; public IPs only literally;
  - the route is owner only (a network user gets 403 on GET and PUT and changes nothing);
  - PUT validates, saves <data_dir>/sandbox_network.json (0600) and applies at once to the running settings (the
    sandbox's allowlist follows); a new engine loads the saved choice over the configuration; no file = unchanged;
  - an explicitly approved network request keeps the full network (limited_network_hosts with network on, mode
    offline = no allowlist), as before;
  - the interface (node): the payload of the form, the Settings section, the PUT on Save and the error shown.
"""

from __future__ import annotations

import json
import os
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from engine.sandbox.network import settings as net_settings
from engine.sandbox.network.settings import NetworkSettingsError, validate, validate_host
from tests.interface.test_review_interface import needs_node, run_node

# --------------------------------------------------------------------------- #
# Validation
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("raw, expected", [
    ("example.org", "example.org"),
    ("  Docs.Example.ORG. ", "docs.example.org"),
    ("https://pypi.org/simple/requests", "pypi.org"),
    ("registry.example.com:8443", "registry.example.com"),
    ("*.example.org", "*.example.org"),
    ("*.co.uk", "*.co.uk"),
    ("8.8.8.8", "8.8.8.8"),
    ("bücher.de", "xn--bcher-kva.de"),
])
def test_valid_hosts(raw, expected):
    assert validate_host(raw) == expected


@pytest.mark.parametrize("raw", [
    "", "   ", "localhost", "LOCALHOST", "foo.localhost", "nas", "printer.local", "router.lan", "box.home.arpa",
    "db.internal", "127.0.0.1", "10.0.0.5", "192.168.1.1", "172.16.0.1", "169.254.169.254", "0.0.0.0", "[::1]",
    "fe80::1", "fd00::1", "100.64.0.1", "http://192.168.1.10:8080/", "*", "*.org", "a*.example.org", "exa*mple.org",
    "*.*.example.org", "example.org/path", "10.0.0.0/8", "8.8.8.0/24", "under_score.org", "-bad.org", "2130706433",
    "192.168.1", "x" * 300 + ".org",
])
def test_invalid_hosts(raw):
    with pytest.raises(NetworkSettingsError):
        validate_host(raw)


def test_validate_mode_presets_and_limits():
    values = validate("OFFLINE", ["registries", "pypi", "pypi", "mdn"], ["example.org", "EXAMPLE.org", ""])
    assert values == {"mode": "offline", "presets": ["registries", "pypi", "mdn"], "hosts": ["example.org"]}
    with pytest.raises(NetworkSettingsError):
        validate("everything", [], [])
    with pytest.raises(NetworkSettingsError):
        validate("all", ["no-such-preset"], [])
    with pytest.raises(NetworkSettingsError):
        validate("all", [], ["example.org", "192.168.1.1"])
    with pytest.raises(NetworkSettingsError):
        validate("all", [], [f"h{i}.example.org" for i in range(net_settings.MAX_HOSTS + 1)])


def test_approved_requests_keep_the_full_network():
    """The limited network replaces only the network decided by the policy: an approved request stays free."""
    from engine.sandbox.core import PROFILE_TASK, limited_network_hosts

    agent = SimpleNamespace(sandbox_network_limited="offline", sandbox_limited_presets=["pypi"],
                            sandbox_limited_hosts=["example.org"])
    assert "example.org" in limited_network_hosts(agent, PROFILE_TASK, network=False)
    assert limited_network_hosts(agent, PROFILE_TASK, network=True) == ()


def test_the_start_up_warm_up_starts_the_allowlist_proxy(monkeypatch):
    """Review 2026-10-29: the first run's plan_for started the proxy (thread, TLS authority) on the event loop."""
    from engine.sandbox.core.plan import warm_limited_network
    from engine.sandbox.network import proxy

    started = []
    monkeypatch.setattr(proxy, "endpoint_for", lambda hosts: started.append(hosts) or SimpleNamespace(folder=None))
    agent = SimpleNamespace(sandbox="task", sandbox_network_limited="offline", sandbox_limited_presets=[],
                            sandbox_limited_hosts=["example.org"])
    assert warm_limited_network(agent) is True and "example.org" in started[0]
    for off in (SimpleNamespace(sandbox="task", sandbox_network_limited="off"),
                SimpleNamespace(sandbox="off", sandbox_network_limited="all", sandbox_limited_hosts=["example.org"])):
        assert warm_limited_network(off) is False
    assert len(started) == 1


# --------------------------------------------------------------------------- #
# Persistence
# --------------------------------------------------------------------------- #

def test_save_applies_and_a_new_engine_loads_it(isolated_settings):
    from engine.sandbox.core import PROFILE_TASK, limited_network_hosts

    agent, data_dir = isolated_settings.agent, isolated_settings.paths.data_dir
    assert agent.sandbox_network_limited == "off"
    assert net_settings.load_saved(isolated_settings) is False and agent.sandbox_network_limited == "off"   # no file
    values = validate("offline", ["docs"], ["*.example.org"])
    net_settings.save(data_dir, agent, values)
    path = net_settings.settings_file(data_dir)
    assert json.loads(path.read_text(encoding="utf-8")) == values and (os.stat(path).st_mode & 0o077) == 0
    assert agent.sandbox_network_limited == "offline" and agent.sandbox_limited_hosts == ["*.example.org"]
    assert "*.example.org" in limited_network_hosts(agent, PROFILE_TASK, network=False)

    agent.sandbox_network_limited, agent.sandbox_limited_presets, agent.sandbox_limited_hosts = "off", [], []
    assert net_settings.load_saved(isolated_settings) is True
    assert net_settings.current(agent) == values


def test_a_tampered_file_is_ignored(isolated_settings):
    path = net_settings.settings_file(isolated_settings.paths.data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"mode": "all", "presets": [], "hosts": ["192.168.1.1"]}), encoding="utf-8")
    assert net_settings.load_saved(isolated_settings) is False
    assert isolated_settings.agent.sandbox_network_limited == "off"
    path.write_text("not json", encoding="utf-8")
    assert net_settings.load_saved(isolated_settings) is False
    path.write_text(json.dumps({"mode": "all", "presets": [], "hosts": 5}), encoding="utf-8")   # not a list
    assert net_settings.load_saved(isolated_settings) is False


# --------------------------------------------------------------------------- #
# Route: owner only
# --------------------------------------------------------------------------- #

def test_route_is_owner_only_and_persists(isolated_settings):
    from engine.main import create_app

    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        local.post("/api/auth/register", json={"username": "owner", "password": "secret1234-test-passphrase"})
        token = local.post("/api/auth/register", json={"username": "mario", "password": "secret1234-test-passphrase"}).json()["token"]
        network, mario = TestClient(app, client=("192.168.1.50", 50000)), {"Authorization": f"Bearer {token}"}
        services = app.state.services

        view = local.get("/api/sandbox-network").json()
        assert view["mode"] == "off" and view["modes"] == ["off", "offline", "all"]
        assert set(view["checked_presets"]) >= {"pypi", "npm", "mdn"}                  # registries + docs (default)
        assert [group["name"] for group in view["groups"]][:2] == ["registries", "docs"]
        assert "pypi.org" in view["allowlist"] and set(view["enforced"]) == {"bubblewrap", "https"}

        assert network.get("/api/sandbox-network", headers=mario).status_code == 403
        refused = network.put("/api/sandbox-network", headers=mario,
                              json={"mode": "all", "presets": [], "hosts": ["evil.example.com"]})
        assert refused.status_code == 403 and services.settings.agent.sandbox_network_limited == "off"
        assert not net_settings.settings_file(services.settings.paths.data_dir).exists()

        bad = local.put("/api/sandbox-network", json={"mode": "all", "presets": [], "hosts": ["192.168.1.20"]})
        assert bad.status_code == 400 and "192.168.1.20" in bad.json()["detail"]
        assert bad.json()["detail_key"].startswith("Addresses of this computer")
        assert local.put("/api/sandbox-network", json={"mode": "sometimes"}).status_code == 400
        assert services.settings.agent.sandbox_network_limited == "off"

        saved = local.put("/api/sandbox-network",
                          json={"mode": "all", "presets": ["pypi"], "hosts": ["https://docs.example.org/x", "*.example.net"]})
        assert saved.status_code == 200
        body = saved.json()
        assert body["mode"] == "all" and body["hosts"] == ["docs.example.org", "*.example.net"]
        assert body["allowlist"] == sorted(["files.pythonhosted.org", "pypi.org", "docs.example.org", "*.example.net"])
        agent = services.settings.agent
        assert (agent.sandbox_network_limited, agent.sandbox_limited_presets) == ("all", ["pypi"])
        stored = json.loads(net_settings.settings_file(services.settings.paths.data_dir).read_text(encoding="utf-8"))
        assert stored == {"mode": "all", "presets": ["pypi"], "hosts": ["docs.example.org", "*.example.net"]}


# --------------------------------------------------------------------------- #
# Interface (node)
# --------------------------------------------------------------------------- #

UI_SCRIPT = """
const ui = await import("__JS__/components/sandbox_network_settings.js");
const r = {};
r.parsed = ui.parseHosts(" example.org\\n*.example.net, example.org ;docs.example.org\\n\\n");
const groups = [{ name: "registries", presets: [{ name: "pypi", hosts: ["pypi.org"] }, { name: "npm", hosts: [] }] },
                { name: "docs", presets: [{ name: "mdn", hosts: [] }] }];
r.payload = ui.buildPayload("offline", new Set(["mdn", "pypi", "unknown"]), "a.org\\nb.org", groups);

const view = { mode: "off", presets: ["registries"], checked_presets: ["pypi", "npm"], hosts: ["x.example.org"],
  modes: ["off", "offline", "all"], groups, allowlist: ["pypi.org", "x.example.org"],
  enforced: { bubblewrap: true, https: false }, max_hosts: 200 };
const requests = [];
let failNext = false;
const client = { request: async (path, options = {}) => {
  requests.push({ path, method: options.method || "GET", body: options.body || null });
  if (options.method === "PUT") {
    if (failNext) { failNext = false; throw new Error("Addresses of this computer or of the local network are not allowed: 10.0.0.1"); }
    return { ...view, ...options.body, checked_presets: options.body.presets };
  }
  return view;
} };
const container = new FakeNode("div");
await ui.renderSandboxNetworkSettings(container, client);
const all = walk(container);
r.title = all.some((n) => n.tagName === "H3" && n.textContent === "Limited network of the sandbox");
const select = all.find((n) => n.tagName === "SELECT");
r.options = select.children.map((o) => o.value);
const boxes = all.filter((n) => n.tagName === "INPUT" && n.attrs.type === "checkbox");
r.checked = boxes.map((b) => b.checked ?? ("checked" in b.attrs));
r.selected = select.children.filter((o) => "selected" in o.attrs).map((o) => o.value);
const area = all.find((n) => n.tagName === "TEXTAREA");
r.hosts = area.value;
r.httpsWarning = container.textContent.includes("cryptography") && !container.textContent.includes("bubblewrap is not");
select.value = "all";
boxes[1].checked = false; boxes[1].dispatchEvent({ type: "change" });
boxes[2].checked = true; boxes[2].dispatchEvent({ type: "change" });
area.value = "new.example.org\\n10.0.0.1";
failNext = true;
buttonWithText(container, "Save").click();
await tick(); await tick();
r.errorShown = walk(container).some((n) => n.className === "error-box" && !n.hidden && n.textContent.includes("10.0.0.1"));
area.value = "new.example.org";
buttonWithText(container, "Save").click();
await tick(); await tick();
r.puts = requests.filter((q) => q.method === "PUT").map((q) => q.body);
r.afterSave = walk(container).find((n) => n.tagName === "TEXTAREA").value;
console.log(JSON.stringify(r));
"""


@needs_node
def test_interface_builds_the_request_and_shows_errors():
    r = run_node(UI_SCRIPT)
    assert r["parsed"] == ["example.org", "*.example.net", "docs.example.org"]
    assert r["payload"] == {"mode": "offline", "presets": ["pypi", "mdn"], "hosts": ["a.org", "b.org"]}
    assert r["title"] and r["options"] == ["off", "offline", "all"] and r["selected"] == ["off"]
    assert r["checked"] == [True, True, False] and r["hosts"] == "x.example.org" and r["httpsWarning"]
    assert r["errorShown"]
    assert r["puts"] == [{"mode": "all", "presets": ["pypi", "mdn"], "hosts": ["new.example.org", "10.0.0.1"]},
                         {"mode": "all", "presets": ["pypi", "mdn"], "hosts": ["new.example.org"]}]
    assert r["afterSave"] == "new.example.org"


def test_settings_panel_mounts_it_for_the_owner_only():
    from pathlib import Path

    source = (Path(__file__).resolve().parents[4] / "interface" / "js" / "components" / "settings_panel.js").read_text(
        encoding="utf-8")
    assert 'import { renderSandboxNetworkSettings } from "./sandbox_network_settings.js";' in source
    assert "if (owner && on(\"coding\")) renderSandboxNetworkSettings(body, this.client);" in source   # + the coding feature (I217)
