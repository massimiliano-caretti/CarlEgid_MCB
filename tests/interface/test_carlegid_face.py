"""
CarlEgid's own face in the interface (owner 2026-11-16), with a fake engine client and the small fake DOM of the r11
review. No persons exist in CarlEgid: the companion window shows the Entity's face only.

  - the animated photograph (companion_photo.js): the buttons' tooltips say "his" for his face, his 3D button stays
    off without his own head; his expression follows the cue of his words (POST /expression {cue, face})
  - the companion window always asks for his face and names him "CarlEgid"
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.interface.test_review_interface import JS, needs_node, run_node  # noqa: E402

PHOTO = """
const { CompanionPhoto } = await import("__JS__/components/companion_photo.js");
const posts = [];
const client = { request: async (path, options = {}) => { posts.push([path, options.body || null]); return { ok: true }; } };
const photo = new CompanionPhoto(document.createElement("iframe"), client,
  { has_3d: false, mode: "3d", gaze: "ahead", webcams: [] });
const controls = photo.modeButtons();
const [photoButton, headButton] = photo.buttons;
const his = { who: photo.who, face: photo.face, mode: photo.mode, photoTitle: photoButton.title,
  headDisabled: headButton.disabled, gazeTitle: photo.gazeButtons[0].title };
photo.setExpression("happy");
await tick();
console.log(JSON.stringify({ his, posts, switchFace: typeof photo.switchFace }));
"""


@needs_node
def test_the_photograph_says_his_face_and_follows_his_words():
    out = run_node(PHOTO)
    assert out["his"] == {"who": "carlegid", "face": "carlegid", "mode": "2d",
                          "photoTitle": "Show the animated photograph", "headDisabled": True,
                          "gazeTitle": "The eyes follow the pointer"}
    assert ["/api/avatar-photo/expression", {"cue": "happy", "face": "carlegid"}] in out["posts"]
    assert out["switchFace"] == "undefined"                      # nobody else to switch to


def test_the_companion_window_shows_and_names_him_only():
    panel = (JS / "components" / "companion_panel.js").read_text(encoding="utf-8")
    assert 'CompanionPhoto.view(this.client, "carlegid")' in panel and '{ face: "carlegid" }' in panel
    assert 'const name = "CarlEgid";' in panel                  # always his name, whatever the face or persona
    assert 'el("img.companion-mark", { src: CARLEGID_FACE' in panel  # by the CE mark of the chat bar's button
    for gone in ("self_watch", "watchSelf", "carlegidIsShown", "carlegid:side", "persona.person"):
        assert gone not in panel, gone
    assert not (JS / "components" / "self_watch.js").exists()
    for name in ("companion_panel.js", "companion_photo.js"):
        assert len((JS / "components" / name).read_text(encoding="utf-8").splitlines()) <= 600
