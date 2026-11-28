"""
The local dev-server preview of the web interface (interface/js/components/local_preview.js, T41), run in node with
the fake DOM of test_terminal_panel.py:
  - only localhost / 127.0.0.1 / [::1], never another host, never CarlEgid's own ports;
  - the frame loads the local address in a sandbox (no popups, no top navigation) without a referrer;
  - "Annotate" lays a layer over the page; a click drops a pin and a note, which goes to the message as
    "[Annotation on <url> at x=..,y=.. of WxH]: text"; an empty note drops the pin and sends nothing.
"""

from __future__ import annotations

from tests.interface.test_terminal_panel import needs_node, run_node


@needs_node
def test_only_local_addresses_and_never_carlegid_itself():
    out = run_node(r"""
const { previewRefusal } = await import("__JS__/components/local_preview.js");
const urls = ["http://localhost:5173/", "http://127.0.0.1:8000/x", "http://[::1]:3000", "https://example.com/",
  "http://192.168.1.2:5173/", "http://localhost:8771/", "http://127.0.0.1:8770/api", "javascript:alert(1)"];
console.log(JSON.stringify(urls.map((url) => previewRefusal(url, ["8770", "8771"]))));
""")
    assert out[:3] == ["", "", ""]
    assert all(out[3:]) and "CarlEgid itself" in out[5] and "CarlEgid itself" in out[6] and "localhost" in out[3]


@needs_node
def test_a_click_on_the_page_becomes_an_annotation_of_the_next_message():
    out = run_node(r"""
const { LocalPreview } = await import("__JS__/components/local_preview.js");
const sent = [];
const view = new LocalPreview("http://localhost:5173/", { onAnnotate: (text) => sent.push(text) });
const frame = byTag(view.root, "iframe")[0];
view.layer.getBoundingClientRect = () => ({ left: 100, top: 50, width: 1024, height: 768 });
const layerHiddenBefore = view.layer.hidden;
await byTag(view.root, "button").find((b) => b.textContent === "Annotate").click();
await view.layer.dispatch("click", { clientX: 220, clientY: 390, target: view.layer });
const input = byTag(view.layer, "input")[0];
input.value = "  the button is cut off ";
await byTag(view.layer, "button").find((b) => b.textContent === "Add the note").click();
await view.layer.dispatch("click", { clientX: 300, clientY: 300, target: view.layer });
await byTag(view.layer, "button").find((b) => b.textContent === "Add the note").click();   // empty: no note
const pins = byClass(view.layer, "local-preview-pin").map((p) => [p.style.left, p.style.top, p.title]);
console.log(JSON.stringify({ sandbox: frame.attrs.sandbox, src: frame.attrs.src, referrer: frame.attrs.referrerpolicy,
  layerHiddenBefore, layerHidden: view.layer.hidden, sent, pins }));
""")
    assert out["src"] == "http://localhost:5173/" and out["referrer"] == "no-referrer"
    assert "allow-popups" not in out["sandbox"] and "allow-top-navigation" not in out["sandbox"]
    assert out["layerHiddenBefore"] is True and out["layerHidden"] is False
    assert out["sent"] == ["[Annotation on http://localhost:5173/ at x=120,y=340 of 1024x768]: the button is cut off"]
    assert out["pins"] == [["120px", "340px", "the button is cut off"]]
