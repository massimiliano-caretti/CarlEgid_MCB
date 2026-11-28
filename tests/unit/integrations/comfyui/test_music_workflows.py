"""
Music checkpoint selection (I76 step 2): ACE-Step v1 stays the default, ACE-Step 1.5 turbo is chosen by
comfyui.music_model.checkpoint (or `family`) and gets the split-file graph of ComfyUI's own blueprint.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.integrations.comfyui import music
from engine.integrations.comfyui.workflows import build_music_workflow

V1 = {"checkpoint": "ace_step_v1_3.5b.safetensors", "steps": 50, "cfg": 5.0, "shift": 5.0}
V15 = {"checkpoint": "acestep_v1.5_turbo.safetensors"}


def _by_class(workflow: dict) -> dict:
    return {node["class_type"]: node["inputs"] for node in workflow.values()}


def test_family_follows_the_checkpoint_name_or_the_explicit_family():
    assert music.music_family(V1) == music.ACE_STEP_V1
    assert music.music_family({}) == music.ACE_STEP_V1
    for name in ("acestep_v1.5_turbo.safetensors", "ace_step_1.5_turbo.safetensors", "ACE15-turbo.safetensors"):
        assert music.music_family({"checkpoint": name}) == music.ACE_STEP_15, name
    assert music.music_family({"checkpoint": "custom.safetensors", "family": "ace_step_15"}) == music.ACE_STEP_15
    assert music.music_family({"checkpoint": "acestep_v1.5_turbo.safetensors", "family": "ACE_STEP_V1"}) == music.ACE_STEP_V1
    assert music.music_family({"checkpoint": "ace_step_v1_3.5b.safetensors", "family": "bogus"}) == music.ACE_STEP_V1


def test_the_v1_graph_is_unchanged():
    nodes = _by_class(build_music_workflow(V1, "pop", "[verse] la la", 30, seed=7))
    assert nodes["CheckpointLoaderSimple"]["ckpt_name"] == "ace_step_v1_3.5b.safetensors"
    assert nodes["TextEncodeAceStepAudio"]["lyrics"] == "[verse] la la"
    assert nodes["EmptyAceStepLatentAudio"]["seconds"] == 30.0
    assert nodes["KSampler"]["seed"] == 7 and nodes["KSampler"]["steps"] == 50 and nodes["KSampler"]["cfg"] == 5.0
    assert "UNETLoader" not in nodes and "TextEncodeAceStepAudio1.5" not in nodes


def test_the_15_graph_maps_lyrics_tags_duration_seed_and_language():
    workflow = build_music_workflow(V15, "italian pop, acoustic guitar, 96 bpm, A minor, 3/4", "[verse] ciao",
                                    42.5, seed=11, filename_prefix="t/m", language="it")
    nodes = _by_class(workflow)
    assert nodes["UNETLoader"]["unet_name"] == "acestep_v1.5_turbo.safetensors"
    assert nodes["DualCLIPLoader"] == {"clip_name1": "qwen_0.6b_ace15.safetensors",
                                       "clip_name2": "qwen_0.6b_ace15.safetensors", "type": "ace", "device": "default"}
    assert nodes["VAELoader"]["vae_name"] == "ace_1.5_vae.safetensors"
    encode = nodes["TextEncodeAceStepAudio1.5"]
    assert encode["tags"].startswith("italian pop") and encode["lyrics"] == "[verse] ciao"
    assert encode["duration"] == 42.5 and encode["seed"] == 11 and encode["language"] == "it"
    assert encode["bpm"] == 96 and encode["keyscale"] == "A minor" and encode["timesignature"] == "3"
    assert encode["generate_audio_codes"] is False                   # no LM configured: DiT-only
    assert nodes["EmptyAceStep1.5LatentAudio"]["seconds"] == 42.5
    sampler = nodes["KSampler"]
    assert (sampler["seed"], sampler["steps"], sampler["cfg"]) == (11, 8, 1.0)
    assert nodes["ModelSamplingAuraFlow"]["shift"] == 3.0
    assert nodes["SaveAudioMP3"]["filename_prefix"] == "t/m"
    for node in workflow.values():                                   # every link points at a node of the graph
        for value in node["inputs"].values():
            if isinstance(value, list):
                assert value[0] in workflow


def test_the_15_settings_override_the_defaults_and_an_lm_turns_on_audio_codes():
    config = {**V15, "ace_step_15": {"lm": "qwen_1.7b_ace15.safetensors", "steps": 12, "bpm": 90,
                                     "keyscale": "D major", "language": "fr"}}
    nodes = _by_class(build_music_workflow(config, "folk", "[verse] bonjour", 20, seed=1))
    assert nodes["DualCLIPLoader"]["clip_name2"] == "qwen_1.7b_ace15.safetensors"
    encode = nodes["TextEncodeAceStepAudio1.5"]
    assert encode["generate_audio_codes"] is True and encode["bpm"] == 90 and encode["keyscale"] == "D major"
    assert encode["language"] == "fr" and nodes["KSampler"]["steps"] == 12


def test_instrumental_and_bad_values_fall_back_safely():
    nodes = _by_class(build_music_workflow(V15, "ambient, 999 bpm, H minor, 5/4", "", 10, seed=3, language="xx"))
    encode = nodes["TextEncodeAceStepAudio1.5"]
    assert encode["lyrics"] == "[instrumental]" and encode["language"] == "unknown"
    assert encode["bpm"] == 300 and encode["keyscale"] == "C major" and encode["timesignature"] == "4"
    assert music.song_language("[verse] hi", "xx", "nope") == "en"
    assert music.song_language("[verse] hi", None, "de") == "de"
    assert music.tags_keyscale("in F# minor", "C major") == "F# minor"
    assert music.tags_timesignature("waltz 6/8", "4") == "6"


def test_generate_music_passes_the_guessed_lyrics_language(monkeypatch):
    from engine.tools.media import generation

    seen = {}

    async def fake_run(context, workflow, *args, **kwargs):
        seen["workflow"] = workflow
        return ["song.mp3"]

    monkeypatch.setattr(generation, "run_comfy_workflow", fake_run)
    context = SimpleNamespace(services=SimpleNamespace(settings=SimpleNamespace(comfyui=SimpleNamespace(music_model=V15))))
    lyrics = ("[verse]\nIl sole che tramonta sul mare e la luna che sale piano, "
              "io ti aspetto qui con il cuore in mano e non ho paura della notte che viene")
    result = asyncio.run(generation.GenerateMusicTool().run({"style": "italian pop", "lyrics": lyrics, "seconds": 30},
                                                            context))
    encode = _by_class(seen["workflow"])["TextEncodeAceStepAudio1.5"]
    assert result.files == ["song.mp3"] and encode["language"] == "it" and encode["duration"] == 30.0
