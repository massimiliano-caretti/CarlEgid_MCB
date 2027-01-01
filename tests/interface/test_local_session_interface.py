"""
SEC-16b: the launcher's one-time code (interface/js/api/local_session.js claimLocalSession), in node with a fake
address bar, history, storage and fetch:
  - #local_code=<code> (the launchers): the address loses the hash at once, the code is traded, the session kept;
  - #local_code=<code>&next=<route> (the VS Code extension): the address becomes #<route>, a hash route made of
    letters, digits and / - _ . only (never "//", a scheme, a query or another hash), so main.js's router shows it;
    a malformed route is ignored: the code is still traded, the page opens at home;
  - the code never stays in the address, whatever the answer;
  - main.js trades the code before its router reads the address (the chat, the "/" command, the board).
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from tests.interface.test_artifacts_interface import needs_node

ROOT = Path(__file__).resolve().parents[2]
JS = ROOT / "interface" / "js"
CODE = "c0de_C0DE-c0de_C0DE"

SETUP = r"""
const store = new Map();
globalThis.localStorage = { getItem: (k) => (store.has(k) ? store.get(k) : null), setItem: (k, v) => store.set(k, String(v)),
  removeItem: (k) => store.delete(k) };
globalThis.location = { hash: "", pathname: "/", search: "?x=1" };
const addresses = [];
globalThis.history = { replaceState: (state, title, url) => { addresses.push(url); location.hash = url.includes("#") ? url.slice(url.indexOf("#")) : ""; } };
const posted = [];
let status = 200;
globalThis.fetch = async (url, options) => { posted.push({ url, body: JSON.parse(options.body), hashThen: location.hash });
  return { ok: status === 200, status, json: async () => ({ token: "lps_session" }) }; };
console.warn = () => {};
const session = await import("__JS__/api/local_session.js");
async function open(hash) {
  location.hash = hash; addresses.length = 0; posted.length = 0; store.clear();
  await session.claimLocalSession({ baseUrl: "http://127.0.0.1:8780" });
  return { addresses: [...addresses], hash: location.hash, codes: posted.map((p) => p.body.code), urls: posted.map((p) => p.url),
    hashThen: posted.map((p) => p.hashThen), kept: session.localSession() };
}
"""


def run(script: str) -> dict:
    result = subprocess.run(["node", "--input-type=module", "-e", (SETUP + script).replace("__JS__", JS.as_uri())],
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


@needs_node
def test_the_launchers_plain_code_works_as_before():
    out = run(f"""
const plain = await open("#local_code={CODE}");
status = 401;
const refused = await open("#local_code={CODE}");
const none = await open("#/c/abc");
const short = await open("#local_code=short");
console.log(JSON.stringify({{ plain, refused, none, short }}));
""")
    assert out["plain"] == {"addresses": ["/?x=1"], "hash": "", "codes": [CODE], "urls": ["http://127.0.0.1:8780/api/auth/local/session"],
                            "hashThen": [""], "kept": "lps_session"}
    assert out["refused"]["addresses"] == ["/?x=1"] and out["refused"]["kept"] is None
    for name in ("none", "short"):                       # no code: nothing done, the address untouched
        assert out[name]["addresses"] == [] and out[name]["codes"] == []


@needs_node
def test_a_safe_next_route_replaces_the_code_in_the_address():
    routes = ["/c/abc_1-2", "/c/c1/command/stats", "/command/remote", "/board", "/"]
    out = run(f"""
const seen = {{}};
for (const route of {json.dumps(routes)}) seen[route] = await open(`#local_code={CODE}&next=${{route}}`);
console.log(JSON.stringify(seen));
""")
    for route in routes:
        seen = out[route]
        assert seen["addresses"] == [f"/?x=1#{route}"], route          # one replace: the code never in the history
        assert seen["hash"] == f"#{route}" and seen["codes"] == [CODE] and seen["kept"] == "lps_session", route
        assert seen["hashThen"] == [f"#{route}"], route                  # out of the address before the request


@needs_node
def test_a_malformed_next_is_ignored_the_code_still_claimed_the_page_at_home():
    bad = ["//evil.example/x", "https://evil.example", "javascript:alert(1)", "/c/x?y=1", "/c/x#y", "/c/%2F..", "c/x",
           "/c/x&next=/board", "/" + "a" * 300, "", "/c/x y", "/c//x"]
    out = run(f"""
const seen = {{}};
for (const route of {json.dumps(bad)}) seen[route] = await open(`#local_code={CODE}&next=${{route}}`);
console.log(JSON.stringify({{ seen, safe: {json.dumps(bad)}.map((r) => session.safeRoute(r)) }}));
""")
    assert out["safe"] == [""] * len(bad)
    for route in bad:
        seen = out["seen"][route]
        assert seen["addresses"] == ["/?x=1"] and seen["hash"] == "", route
        assert seen["codes"] == [CODE] and seen["kept"] == "lps_session", route


def test_main_trades_the_code_before_its_router_reads_the_address():
    source = (JS / "main.js").read_text(encoding="utf-8")
    body = source[source.index("async function main()"):]
    claim = body.index("await claimLocalSession(")
    for reader in ("location.hash.match(SHARED_HASH_PATTERN)", "location.hash.match(CONVERSATION_HASH_PATTERN)",
                   "location.hash.match(COMMAND_HASH_PATTERN)", "new AgentsBadge("):    # the board: AgentsBadge (#/board)
        assert claim < body.index(reader), reader
    assert not re.search(r"location\.hash", body[:claim]), "nothing reads the address before the code is traded"
    assert 'BOARD_HASH = "#/board"' in (JS / "components" / "agents_badge.js").read_text(encoding="utf-8")


def test_the_companion_page_trades_the_extensions_code_before_it_starts():
    source = (JS / "companion_page.js").read_text(encoding="utf-8")
    assert "await claimLocalSession(new EngineClient(" in source        # its window has a browser profile of its own
    assert source.index("await claimLocalSession(") < source.index("new CarlEgidCompanion(")
