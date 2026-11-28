"""
Whose voice reads an answer (engine/assistant/speech/answering_voice.py, owner 2026-11-16): her reading voice with her
self on, CarlEgid's male voice (nicola, else riccardo) with it off, a persona's own voice always first; the /synthesize
route asks for his voice with speaker "carlegid".
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.assistant.speech import answering_voice

SPEECH = SimpleNamespace(carlegid_voice="nicola", carlegid_voice_fallback="riccardo")
BOTH = ["paola", "riccardo", "sara", "nicola"]


def test_his_voice_only_with_her_self_off():
    assert answering_voice.voice_for(False, "", SPEECH, lambda: BOTH) == "nicola"
    assert answering_voice.voice_for(True, "", SPEECH, lambda: BOTH) is None          # her voice, unchanged
    assert answering_voice.voice_for(None, "", SPEECH, lambda: BOTH) is None          # no self: unchanged


def test_a_personas_own_voice_wins_and_the_fallback_when_nicola_is_missing():
    assert answering_voice.voice_for(False, "saved:anna", SPEECH, lambda: BOTH) is None
    assert answering_voice.voice_for(False, "", SPEECH, lambda: ["paola", "riccardo"]) == "riccardo"
    assert answering_voice.voice_for(False, "", SPEECH, lambda: ["paola"]) is None    # none installed: as before
    switched_off = SimpleNamespace(carlegid_voice="", carlegid_voice_fallback="riccardo")
    assert answering_voice.voice_for(False, "", switched_off, lambda: BOTH) is None
    assert answering_voice.voice_for(False, "", None, lambda: BOTH) is None           # no speech settings


def test_the_installed_italian_male_voices_are_configured_by_default():
    from engine.core.settings.voice import SpeechSettings

    defaults = SpeechSettings()
    assert defaults.kokoro_voices[defaults.carlegid_voice] == "im_nicola"            # Kokoro, Italian, male


def _services(voices):
    used = []

    def synthesize(text, voice=None, speed=1.0, pitch=1.0, **timed):
        used.append(voice)
        return b"RIFF"
    return used, SimpleNamespace(personas=None, settings=SimpleNamespace(speech=SPEECH), conversations=None,
                                 tts=SimpleNamespace(synthesize=synthesize, available_voices=lambda: voices))


def test_the_synthesis_route_reads_with_his_voice_for_speaker_carlegid():
    """The route passes self_on=False only for speaker "carlegid" (the Entity's own voice); any other reading keeps
    the requested voice (no person: never a self to read)."""
    from engine.api.routes.devices import speech

    used, services = _services(BOTH)
    body = speech.SynthesisRequest(text="Ciao", voice="paola")
    asyncio.run(speech._synthesize(body, "owner", services, self_on=False))
    assert used[-1] == "nicola"
    asyncio.run(speech._synthesize(body, "owner", services))  # self_on None: the requested voice
    assert used[-1] == "paola"
