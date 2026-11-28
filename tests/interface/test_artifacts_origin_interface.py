"""
The interface on the artifacts origin (docs/ARTIFACTS.md §2), in node:
  - page paths resolve on the artifacts origin (runtime-config artifacts_url), on the engine when it is off;
  - allow-same-origin only for a frame on the artifacts origin, never for one at the interface's own origin;
  - an older version is framed under the owner's key (the artifacts origin accepts no session);
  - the bridge answers only messages from exactly the artifacts origin, from its own frame, with the nonce; an opaque
    frame keeps "null"; its answers go to that exact origin, never "*".
And the interface's server gives artifacts_url at the engine's second port, in single-address mode too.
"""

from __future__ import annotations

import importlib.util
import json
import urllib.request
from functools import partial
from pathlib import Path

from tests.interface.test_terminal_panel import needs_node, run_node

ROOT = Path(__file__).resolve().parents[2]
UI = "http://127.0.0.1:8771"
PAGES = "http://127.0.0.1:8772"

SETUP = f"""
globalThis.location = {{ origin: "{UI}", href: "{UI}/", hash: "", pathname: "/", search: "" }};
const api = await import("__JS__/components/artifacts_api.js");
const bridgeModule = await import("__JS__/components/artifact_bridge.js");
const on = {{ baseUrl: "{UI}", artifactsUrl: "{PAGES}", url(path) {{ return this.baseUrl + path; }},
  async request(path) {{ if (path.endsWith("/capabilities")) return {{ artifact_id: "a1", declared: [] }}; return {{}}; }} }};
const off = {{ ...on, artifactsUrl: "" }};
const same = {{ ...on, artifactsUrl: "{UI}" }};               // misconfigured: the interface's own origin
const frameOf = (src, sandbox) => ({{ src, contentWindow: {{ posted: [], postMessage(m, t) {{ this.posted.push(t); }} }},
  sandbox: {{ contains: (token) => sandbox.split(" ").includes(token) }}, addEventListener() {{}}, removeEventListener() {{}} }});
"""


@needs_node
def test_addresses_and_sandboxes_follow_the_artifacts_origin():
    out = run_node(SETUP + r"""
const record = { id: "a1", current_version: 3, frame_url: "/a/a1/@k1/", view_url: "/a/a1/@k1/" };
console.log(JSON.stringify({
  address: [api.artifactAddress(on, "/a/a1/@k/"), api.artifactAddress(off, "/a/a1/@k/"), api.artifactAddress(same, "/a/x/"),
            api.artifactAddress(on, "https://elsewhere/a/x/")],
  frames: [api.frameUrl(on, record), api.frameUrl(on, record, 2), api.frameUrl(off, record, 2)],
  sandbox: [api.frameSandbox(on, "http://127.0.0.1:8772/a/a1/@k/"), api.frameSandbox(on, "http://127.0.0.1:8771/a/a1/@k/"),
            api.frameSandbox(off, "http://127.0.0.1:8772/a/a1/"), api.frameSandbox(same, "http://127.0.0.1:8771/a/a1/"),
            api.frameSandbox(on, "javascript:alert(1)")],
}));
""")
    assert out["address"] == [f"{PAGES}/a/a1/@k/", f"{UI}/a/a1/@k/", f"{UI}/a/x/", "https://elsewhere/a/x/"]
    assert out["frames"] == [f"{PAGES}/a/a1/@k1/", f"{PAGES}/a/a1/@k1/v/2/", f"{UI}/a/a1/@k1/v/2/"]
    own = "allow-scripts allow-same-origin allow-popups allow-modals allow-downloads allow-forms"
    assert out["sandbox"] == [own, "allow-scripts", "allow-scripts", "allow-scripts", "allow-scripts"]


@needs_node
def test_the_bridge_requires_exactly_the_artifacts_origin():
    out = run_node(SETUP + r"""
const { ArtifactBridge, acceptable, frameOrigin } = bridgeModule;
const own = frameOf(`${"http://127.0.0.1:8772"}/a/a1/@k/`, "allow-scripts allow-same-origin");
const opaque = frameOf("http://127.0.0.1:8772/a/a1/@share/", "allow-scripts");
const atInterface = frameOf("http://127.0.0.1:8771/a/a1/", "allow-scripts allow-same-origin");
const origins = [frameOrigin(own, on.artifactsUrl), frameOrigin(opaque, on.artifactsUrl), frameOrigin(atInterface, on.artifactsUrl),
                 frameOrigin(own, "")];
const bridge = new ArtifactBridge({ frame: own, artifactId: "a1", client: on, origin: origins[0] });
bridge.frameSource(own.src);
const nonce = bridge.nonce;
const message = (extra = {}) => ({ source: own.contentWindow, origin: "http://127.0.0.1:8772",
  data: { carlegid: 1, nonce, id: 1, method: "capabilities", params: {} }, ...extra });
const verdicts = {
  good: acceptable(message(), own.contentWindow, origins[0], nonce),
  opaque: acceptable(message({ origin: "null" }), own.contentWindow, origins[0], nonce),
  ui: acceptable(message({ origin: "http://127.0.0.1:8771" }), own.contentWindow, origins[0], nonce),
  otherPort: acceptable(message({ origin: "http://127.0.0.1:8773" }), own.contentWindow, origins[0], nonce),
  otherFrame: acceptable(message({ source: opaque.contentWindow }), own.contentWindow, origins[0], nonce),
  noNonce: acceptable(message({ data: { carlegid: 1, nonce: "", id: 1, method: "capabilities" } }), own.contentWindow, origins[0], nonce),
};
await bridge.handle(message());
console.log(JSON.stringify({ origins, verdicts, targets: own.contentWindow.posted }));
""")
    assert out["origins"] == [PAGES, "null", "null", "null"]
    assert out["verdicts"] == {"good": True, "opaque": False, "ui": False, "otherPort": False, "otherFrame": False,
                               "noNonce": False}
    assert out["targets"] == [PAGES]                                   # answered to that origin only, never "*"


def _module():
    spec = importlib.util.spec_from_file_location("serve_interface_origin", ROOT / "interface/serve_interface.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _config(module, **options) -> dict:
    import threading

    handler = partial(module.InterfaceRequestHandler, engine_port=8770, scheme="http", **options)
    server = module.InterfaceServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{server.server_address[1]}/runtime-config.json", timeout=10) as r:
            return json.loads(r.read())
    finally:
        server.shutdown()


def test_runtime_config_names_the_artifacts_origin_also_with_one_address():
    module = _module()
    assert _config(module, artifacts_port=8772)["artifacts_url"] == "http://127.0.0.1:8772"
    single = _config(module, artifacts_port=8772, single_address=True)
    assert single["artifacts_url"] == "http://127.0.0.1:8772" and single["engine_url"] != single["artifacts_url"]
    assert _config(module)["artifacts_url"] == ""                    # off: the pages stay at the engine


@needs_node
def test_the_page_adopts_the_nonce_at_a_hash_change():
    """A page of the artifacts origin can commit before the viewer adds the nonce (a cached page loads at once): the
    fragment-only change is a same-document navigation, so the page bridge takes the nonce at the hash change."""
    from engine.assistant.artifacts.runtime.bridge import BRIDGE_SOURCE

    out = run_node(f"const PAGE_SOURCE = {json.dumps(BRIDGE_SOURCE)};\n" + r"""
const listeners = {}, posted = [];
const parentWindow = { postMessage(data, target) { posted.push({ data, target }); } };
const pageWindow = { parent: parentWindow, addEventListener(name, handler) { listeners[name] = handler; } };
const pageLocation = { hash: "", pathname: "/a/a1/@k/", search: "" };
const replaced = [];
new Function("window", "location", "history", PAGE_SOURCE)(pageWindow, pageLocation, { replaceState(s, t, url) { replaced.push(url); } });
const before = await pageWindow.carlegid.capabilities().then(() => "answered", (error) => error.message);
pageLocation.hash = "#carlegid-bridge=abcdefghijklmnop1234&carlegid-ask=Chiedi";
listeners.hashchange();
pageWindow.carlegid.capabilities();
pageLocation.hash = "#carlegid-bridge=zzzzzzzzzzzzzzzzzzzz";       // a second hash never replaces the nonce
listeners.hashchange();
console.log(JSON.stringify({ before, nonce: posted.map((p) => p.data.nonce), label: pageWindow.carlegid.askLabel, replaced }));
process.exit(0);
""")
    assert "Open this page in CarlEgid" in out["before"]
    assert out["nonce"] == ["abcdefghijklmnop1234"] and out["label"] == "Chiedi" and out["replaced"] == ["/a/a1/@k/"]
