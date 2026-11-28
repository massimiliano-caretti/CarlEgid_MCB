"""
"Capture a window" in the web interface (components/window_capture.js), node with fakes:

  - the browser is asked for a WINDOW (displaySurface "window", this tab and whole screens excluded), one frame
    becomes a PNG file named window_<date>.png and the stream stops at once;
  - a closed picker is no error (null), other errors are thrown; without getDisplayMedia / a secure page the
    capture is reported unsupported (the button is hidden);
  - the composer: the click attaches the file; nothing is captured without a click.
"""

from __future__ import annotations

from tests.interface.test_slash_menu import FAKE_DOM, needs_node, run_node

SCRIPT = """
const capture = await import("__JS__/components/window_capture.js");
globalThis.File = class File { constructor(parts, name, options) { this.parts = parts; this.name = name; this.type = options.type; } };
const r = {};
const stopped = [];
let asked = null;
const stream = { getTracks: () => [{ stop: () => stopped.push("video") }] };
const media = { getDisplayMedia: async (options) => { asked = options; return stream; } };
const doc = { createElement: (tag) => tag === "video"
  ? { videoWidth: 640, videoHeight: 400, play: async () => {}, addEventListener() {} }
  : { width: 0, height: 0, getContext: () => ({ drawImage: (v, x, y, w, h) => { r.drawn = [w, h]; } }),
      toBlob: (callback, type) => callback({ type, size: 10 }) } };
const file = await capture.captureWindowFile({ mediaDevices: media, doc, now: () => new Date(2026, 10, 7, 9, 5, 3) });
r.name = file.name; r.type = file.type; r.asked = asked; r.stopped = stopped;
const cancelled = { getDisplayMedia: async () => { const e = new Error("no"); e.name = "NotAllowedError"; throw e; } };
r.cancelled = await capture.captureWindowFile({ mediaDevices: cancelled, doc });
const broken = { getDisplayMedia: async () => { throw new TypeError("boom"); } };
try { await capture.captureWindowFile({ mediaDevices: broken, doc }); r.broken = "no error"; } catch (error) { r.broken = error.message; }
r.supported = [capture.windowCaptureSupported({ isSecureContext: true, navigator: { mediaDevices: media } }),
  capture.windowCaptureSupported({ isSecureContext: false, navigator: { mediaDevices: media } }),
  capture.windowCaptureSupported({ isSecureContext: true, navigator: {} })];
console.log(JSON.stringify(r));
"""


@needs_node
def test_one_window_frame_becomes_a_png_and_the_sharing_stops():
    out = run_node(SCRIPT)
    assert out["name"] == "window_20261107_090503.png" and out["type"] == "image/png"
    assert out["asked"]["video"] == {"displaySurface": "window"} and out["asked"]["audio"] is False
    assert out["asked"]["selfBrowserSurface"] == "exclude" and out["asked"]["monitorTypeSurfaces"] == "exclude"
    assert out["drawn"] == [640, 400] and out["stopped"] == ["video"]
    assert out["cancelled"] is None and out["broken"] == "boom"
    assert out["supported"] == [True, False, False]


COMPOSER_SCRIPT = FAKE_DOM + """
globalThis.window = { addEventListener() {}, matchMedia: () => ({ matches: false, addEventListener() {} }), location: { origin: "x" } };
FakeNode.prototype.remove = function remove() {};
const toastLayer = new FakeNode("div");
Object.assign(document, { addEventListener() {}, getElementById: (id) => (id === "toast-layer" ? toastLayer : null) });
globalThis.File = class File { constructor(parts, name, options) { this.name = name; this.type = options.type; } };
delete globalThis.navigator;
globalThis.navigator = {};
const { Composer } = await import("__JS__/components/composer.js");
const r = {};
const added = [];
const composer = Object.create(Composer.prototype);
Object.assign(composer, { readOnly: false, addFiles: async (files) => { added.push(...files.map((f) => f.name)); } });
globalThis.isSecureContext = false;
await composer.captureWindow();                            // unsupported: a message, nothing attached
r.unsupported = [added.length, toastLayer.children.length];
globalThis.isSecureContext = true;
let asked = 0;
navigator.mediaDevices = { getDisplayMedia: async () => { asked += 1;
  return { getTracks: () => [{ stop() {} }] }; } };
const realCreate = document.createElement;
document.createElement = (tag) => tag === "video" ? { videoWidth: 4, videoHeight: 3, play: async () => {}, addEventListener() {} }
  : tag === "canvas" ? { getContext: () => ({ drawImage() {} }), toBlob: (cb) => cb({}) } : realCreate(tag);
r.beforeClick = asked;                                     // nothing captured by itself
await composer.captureWindow();
r.afterClick = [asked, added.length, added[0].startsWith("window_")];
composer.readOnly = true;
await composer.captureWindow();
r.readOnly = asked;
console.log(JSON.stringify(r));
"""


@needs_node
def test_composer_attaches_the_window_only_on_the_click():
    out = run_node(COMPOSER_SCRIPT)
    assert out["unsupported"] == [0, 1]
    assert out["beforeClick"] == 0 and out["afterClick"] == [1, 1, True]
    assert out["readOnly"] == 1                                # a read-only chat: no capture
