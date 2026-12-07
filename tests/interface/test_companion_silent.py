"""
Her window's speaker and microphone switches, its size and its title (the owner, 2026-11-12 / 2026-11-16): speaker off
= no voice, microphone off = no microphone, her lips still say the words (silent_speech.js textLevels from the text's syllables); large or docked in the bar; only her name on top.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
COMPONENTS = ROOT / "interface" / "js" / "components"
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not available")

SCRIPT = """
const { textLevels, textSeconds, RATE } = await import("__JS__");
const one = textLevels("Ciao, come stai?");
console.log(JSON.stringify({ rate: RATE, n: one.length, max: Math.max(...one), min: Math.min(...one),
  seconds: textSeconds("Ciao, come stai?"), longer: textSeconds("Ciao, come stai? Io sto bene, grazie davvero."),
  empty: textLevels("").length, capped: textSeconds("ba ".repeat(5000)) }));
"""


@needs_node
def test_the_words_become_lips_at_a_speaking_pace():
    script = SCRIPT.replace("__JS__", (COMPONENTS / "silent_speech.js").as_uri())
    result = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    out = json.loads(result.stdout.strip().splitlines()[-1])
    assert out["rate"] == 100 and out["empty"] == 0
    assert 0 < out["max"] <= 1 and out["min"] == 0            # the mouth opens and closes, never past 1
    assert 1.0 < out["seconds"] < 3.0 and out["longer"] > out["seconds"]   # 5 syllables, a comma, a stop
    assert out["capped"] == 60                                 # one piece never mimed past 60 s


def test_silent_means_no_voice_and_no_microphone_but_the_lips():
    output = (COMPONENTS / "voice_output.js").read_text(encoding="utf-8")
    listen = (COMPONENTS / "voice_input.js").read_text(encoding="utf-8")
    panel = (COMPONENTS / "companion_panel.js").read_text(encoding="utf-8")
    main = (ROOT / "interface" / "js" / "main.js").read_text(encoding="utf-8")
    chat = (ROOT / "interface" / "js" / "chat_controller.js").read_text(encoding="utf-8")
    assert "if (this.silent) return this.mime(spoken, generation);" in output     # never synthesised
    assert "if (this.silent) throw new Error" in listen                          # never the microphone
    assert "!appState.get(\"companionMicOff\")" in main                          # nor the wake word
    assert "this.voiceOutput.silent || this.voiceOutput.aloud" in chat           # every answer: her lips, or her voice
    assert "this.avatar.speakText(text)" in panel and "mouthFromText(text)" in panel
    assert "const mute = Boolean(shown && !this.speakerOn);" in panel            # only while her window shows
    assert "const deaf = Boolean(shown && !this.micOn);" in panel
    assert "silentCompanion: mute && deaf" in panel                              # the old flag: both off


def test_her_window_large_in_the_bar_and_only_carlegids_name():
    panel = (COMPONENTS / "companion_panel.js").read_text(encoding="utf-8")
    css = (ROOT / "interface" / "css" / "companion.css").read_text(encoding="utf-8")
    assert 'const name = "CarlEgid";' in panel and "persona.person" not in panel   # no persons: no person's name
    assert "persona.emoji" not in panel.split("markName()")[1].split("syncVisibility")[0]   # nor a persona's emoji
    assert 'this.setSize("min")' in panel and 'this.setSize(this.size === "max" ? "normal" : "max")' in panel
    assert ".companion-panel.maximized" in css and ".companion-dock" in css


def test_silent_keeps_her_window_open_and_its_buttons_sit_under_her_picture():
    """The owner, 2026-11-12: "il bottone audio fa sparire la finestra", "lo voglio sotto assieme agli altri"."""
    panel = (COMPONENTS / "companion_panel.js").read_text(encoding="utf-8")
    voice = (ROOT / "interface" / "js" / "chat_voice.js").read_text(encoding="utf-8")
    assert 'appState.setPreference("companion", true)' in panel                  # opened by the voice conversation
    assert "[header, canvas, buttons, status]" in panel                    # under the picture
    assert "[this.speakerButton, this.micButton]" in panel and 'el("span.companion-name"), minimize, this.sizeButton' in panel
    assert "if (!silent) {" in voice                                            # ends quietly


def test_silent_remembered_never_blocks_the_voice_conversation_and_never_says_the_microphone_failed():
    """The owner, 2026-11-12: "non si apre la finestra e dice microfono non disponibile", then "adesso non sente più":
    the voice conversation starting is her switch turning green, never a refusal."""
    voice = (ROOT / "interface" / "js" / "chat_voice.js").read_text(encoding="utf-8")
    assert 'if (on && !appState.get("preferences").companionMic) appState.setPreference("companionMic", true);' in voice
    assert "const silent = this.voiceInput.silent;                   // read before" in voice
    assert voice.count("if (this.voiceInput.silent) return showToast(") == 2      # dictation and voice note


def test_two_voice_switches_speaker_and_microphone_green_on_grey_off():
    """The owner, 2026-11-12: grey = off ("niente rosso", "togli la x"); 2026-11-16: "due, uno per il microfono ed uno
    per l'altoparlante, indipendenti" (behaviour in test_companion_mic_speaker.py)."""
    panel = (COMPONENTS / "companion_panel.js").read_text(encoding="utf-8")
    voice = (ROOT / "interface" / "js" / "chat_voice.js").read_text(encoding="utf-8")
    chat = (ROOT / "interface" / "js" / "chat_controller.js").read_text(encoding="utf-8")
    css = (ROOT / "interface" / "css" / "companion.css").read_text(encoding="utf-8")
    assert "[icon(ICONS.speaker)]" in panel and "[icon(ICONS.mic)]" in panel and "voice-x" not in panel   # no X
    assert "preferences.companion && preferences.companionMic" in voice          # the microphone drives the conversation
    assert "appState.set({ voiceRequest: Date.now() })" in panel                # green again after a failed microphone
    assert "var(--carlegid-ring, #10a37f)" in css                                # CarlEgid's green
    assert "watchCompanionVoice()" in voice and "this.watchCompanionVoice();" in chat
    assert "if (wanted === before) return;" in voice                             # only on a change: never a retry loop
    assert ".companion-voice.on" in css and ".companion-voice:not(.on)" in css and "#d33a2c" not in css   # no red
    assert 'el("button.toggle-chip.companion-voice.companion-speaker"' in panel   # bordered like the other buttons
    assert 'el("button.toggle-chip.companion-voice.companion-mic"' in panel


def test_she_never_follows_the_pointer_unless_its_button_is_pressed():
    """The owner, 2026-11-12: the avatar app's own page follows the pointer by itself while it moves over the picture
    (its motion panel's "Follow pointer", on by default): the picture never receives the pointer; only her Pointer
    button sends where it is."""
    css = (ROOT / "interface" / "css" / "companion.css").read_text(encoding="utf-8")
    photo = (COMPONENTS / "companion_photo.js").read_text(encoding="utf-8")
    assert ".companion-photo { pointer-events: none;" in css
    # in the window that shows her (the page, or her own window out of the browser: companion_popout.js)
    assert 'if (this.gaze !== "pointer") return;' in photo
    assert 'this.pointerView.addEventListener("pointermove", this.onPointer);' in photo
    assert photo.count('addEventListener("pointermove"') == 1
