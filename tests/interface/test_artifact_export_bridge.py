"""
A page's export through the interface's bridge (components/artifact_export_bridge.js): the viewer's export route is
asked for the version the frame shows (its address's /v/<n>/, else the current one), the file is saved by the
interface's window with the engine's name, and the page gets {name, size, type}; format "" lists the formats; a format
the kind does not list, an odd one or a failed export is refused with nothing saved.
"""

from __future__ import annotations

import base64

from tests.interface.test_slash_menu import FAKE_DOM, needs_node, run_node

SCRIPT = FAKE_DOM + """
const { exportCall, frameVersion } = await import("__JS__/components/artifact_export_bridge.js");
const sent = [], saved = [], formats = ["docx", "md", "pdf"];
function bridge(src) {
  return { artifactId: "a 1", frame: { src }, save: (blob, name) => saved.push({ name, type: blob.type, size: blob.size }),
           call: async (url) => { sent.push(url); const format = new URL(url, "http://x").searchParams.get("format");
             return format === "pdf" ? { ok: false, message: "PDF export needs Chrome", formats }
               : { ok: true, filename: "Report." + format, media_type: "application/x-test", base64: "__DATA__", formats }; } };
}
const refused = async (promise) => { try { await promise; return null; } catch (error) { return [error.status, error.message]; } };
const out = {
  formats: await exportCall(bridge("https://apps.test/a/a1/#carlegid-bridge=n"), { format: "" }),
  docx: await exportCall(bridge("https://apps.test/a/a1/@key/v/3/#carlegid-bridge=n"), { format: ".DOCX" }),
  pdf: await refused(exportCall(bridge("https://apps.test/a/a1/"), { format: "pdf" })),
  odd: await refused(exportCall(bridge("https://apps.test/a/a1/"), { format: "../x" })),
  unlisted: await refused(exportCall(bridge("https://apps.test/a/a1/"), { format: "xlsx" })),
  versions: [frameVersion("/a/x/v/12/"), frameVersion("/a/x/"), frameVersion("/a/x/#v/4/"), frameVersion("")],
  sent, saved };
console.log(JSON.stringify(out));
"""


@needs_node
def test_the_export_reaches_the_viewers_route_and_the_interface_saves_it():
    data = base64.b64encode(b"PK\x03\x04 a word file").decode("ascii")
    out = run_node(SCRIPT.replace("__DATA__", data))
    base = "/api/artifacts/a%201/export?format="
    assert out["formats"] == {"formats": ["docx", "md", "pdf"]}
    assert out["docx"] == {"name": "Report.docx", "size": 16, "type": "application/x-test"}
    assert out["saved"] == [{"name": "Report.docx", "type": "application/x-test", "size": 16}]   # only that one
    assert out["pdf"] == [409, "PDF export needs Chrome"]
    assert out["odd"][0] == 400 and out["unlisted"][0] == 400
    assert out["sent"] == [base, base + "docx&version=3", base + "pdf", base + "xlsx"]      # the odd one never sent
    assert out["versions"] == [12, None, None, None]
