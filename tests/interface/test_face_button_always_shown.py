"""
The face of who answers (the voice conversation button, persona_face.js) is a fixed icon of the chat box's row in
every state: empty or typed, attachments, busy, model unloaded, compact row, narrow window. No stylesheet may hide it.
"""

import re
from pathlib import Path

CSS = Path(__file__).resolve().parents[2] / "interface" / "css"


def _rules(text: str):
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)            # comments (rules switched off) do not count
    return re.findall(r"([^{}]+)\{([^{}]*)\}", text)


def test_no_rule_hides_the_face_button():
    hiding = []
    for sheet in CSS.glob("*.css"):
        for selector, body in _rules(sheet.read_text(encoding="utf-8")):
            # the button itself (the last part of a selector): the picture inside it may give its place to another
            targets = [part.split()[-1] for part in selector.split(",") if part.strip()]
            if any("voice-mode-button" in target for target in targets) and re.search(r"display\s*:\s*none|visibility\s*:\s*hidden", body):
                hiding.append(f"{sheet.name}: {selector.strip()}")
    assert hiding == [], hiding


def test_the_face_is_drawn_in_the_row_with_its_order():
    plus = (CSS / "composer_plus.css").read_text(encoding="utf-8")
    assert ".composer .composer-row .voice-mode-button { order: 140; }" in plus
