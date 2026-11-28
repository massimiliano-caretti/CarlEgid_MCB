"""Only one Entity speaks in CarlEgid: its mark on every answer, on the home and in the notifications; no person's
shield exists any more (utils/icons.js)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_the_mark_is_always_carlegids():
    script = """
const icons = await import(process.argv[1]);
console.log(JSON.stringify({ avatar: icons.FRAMEWORK_AVATAR, home: icons.welcomeMark(), icon: icons.FRAMEWORK_ICON,
  shield: typeof icons.personShield, shown: typeof icons.setPersonShown, colour: icons.genderColour("feminine") }));
"""
    module = (ROOT / "interface/js/utils/icons.js").as_uri()
    result = subprocess.run(["node", "--input-type=module", "-e", script, module], capture_output=True, text=True,
                            timeout=30, check=True)
    found = json.loads(result.stdout)
    assert found["avatar"] == "assets/carlegid.svg" and found["home"] == "assets/carlegid-mcb.svg"
    assert found["icon"] == "assets/carlegid-192.png"
    assert found["shield"] == "undefined" and found["shown"] == "undefined"
    assert found["colour"] == "#db2777"                       # a user's own circle in the account menu stays
    assert not (ROOT / "interface/assets/person.svg").exists() and not (ROOT / "interface/assets/person-192.png").exists()


def test_the_chat_view_never_freezes_the_turn_context_with_a_spread():
    source = (ROOT / "interface/js/components/chat_view.js").read_text(encoding="utf-8")
    assert "{ ...turnContext," not in source and "getOwnPropertyDescriptors(turnContext)" in source
