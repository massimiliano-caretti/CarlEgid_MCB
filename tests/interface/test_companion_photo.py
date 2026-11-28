"""
Her photograph's mouth (companion_photo.js levels()): the loudness of her voice, RATE a second, scaled to its loud end,
silence a closed mouth; and the companion window hands her audio to the photograph instead of its own analyser.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
JS = ROOT / "interface" / "js" / "components" / "companion_photo.js"
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not available")

SCRIPT = """
const { levels } = await import("__JS__");
const rate = 8000, quiet = new Float32Array(800), loud = new Float32Array(1600);
for (let i = 0; i < loud.length; i++) loud[i] = 0.5 * Math.sin(i / 3);
const voice = new Float32Array([...quiet, ...loud, ...quiet]);
const out = levels(voice, rate);
console.log(JSON.stringify({ n: out.length, first: out.slice(0, 8), middle: out.slice(12, 18), last: out.at(-1),
                             silent: levels(new Float32Array(800), rate) }));
"""


@needs_node
def test_her_voice_loudness_becomes_mouth_levels():
    result = subprocess.run(["node", "--input-type=module", "-e", SCRIPT.replace("__JS__", JS.as_uri())],
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    out = json.loads(result.stdout.strip().splitlines()[-1])
    assert out["n"] == 40                                     # 0.4 s at 100 a second
    assert out["first"] == [0] * 8 and out["last"] == 0       # silence: a closed mouth
    assert all(0.9 <= value <= 1 for value in out["middle"])  # her voice: open, never above 1
    assert set(out["silent"]) == {0}


def test_the_companion_hands_her_audio_to_the_photograph():
    panel = (ROOT / "interface" / "js" / "components" / "companion_panel.js").read_text(encoding="utf-8")
    assert "this.avatar.speakAudio(audio)" in panel and 'CompanionPhoto.view(this.client, "carlegid")' in panel


CLIP = """
const { clipId } = await import("__JS__");
const bytes = new TextEncoder().encode("RIFF her voice");
console.log(JSON.stringify({ id: await clipId(bytes.buffer) }));
"""


@needs_node
def test_her_clip_is_named_by_its_sha1_as_the_engine_names_it():
    import hashlib

    result = subprocess.run(["node", "--input-type=module", "-e", CLIP.replace("__JS__", JS.as_uri())],
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout.strip().splitlines()[-1])["id"] == hashlib.sha1(b"RIFF her voice").hexdigest()
    source = JS.read_text(encoding="utf-8")
    assert "audio_id: id, at: from / RATE" in source                              # the moment the levels start
