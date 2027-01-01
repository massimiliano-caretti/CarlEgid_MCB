"""The photo preset (photo_preset.py): measured for FLUX 3, chosen by the GPU's memory (a smaller card a smaller
picture), the section's own for another model or an unknown GPU, overridable in comfyui.photo_preset."""

from __future__ import annotations

from engine.integrations.comfyui.photo_preset import PLAIN, TIERS, choose, measured

FLUX3 = {"unet": "flux-3-image-klein-Q8_0.gguf", "clip": "qwen3vl_4b_fp8_scaled.safetensors", "clip_type": "flux3",
         "vae": "flux3-klein-vae.safetensors", "steps": 16, "width": 1024, "height": 1024}
ZIMAGE = {"unet": "z_image_turbo_bf16.safetensors", "clip": "qwen_3_4b.safetensors", "clip_type": "lumina2",
          "vae": "ae.safetensors", "steps": 8}


def test_the_tiers_go_down_with_the_memory():
    big, middle, small = (choose(FLUX3, vram) for vram in (24576, 6144, 4096))
    assert big == TIERS[0][1] and middle == TIERS[1][1] and small == TIERS[2][1]
    assert choose(FLUX3, 8192) == TIERS[0][1]               # the measured 8 GB card
    pixels = [preset.width * preset.height for preset in (big, middle, small)]
    assert pixels == sorted(pixels, reverse=True) and all(preset.steps for preset in (big, middle, small))
    assert [least for least, _ in TIERS] == sorted((least for least, _ in TIERS), reverse=True) and TIERS[-1][0] == 0


def test_another_model_or_an_unknown_gpu_keeps_the_sections_own():
    assert measured(FLUX3) and not measured(ZIMAGE)
    assert choose(ZIMAGE, 8192) is PLAIN and choose(FLUX3, None) is PLAIN and choose({}, 8192) is PLAIN
    assert PLAIN.steps is None and PLAIN.size(None, None) == (None, None)


def test_the_settings_override_it():
    custom = choose(FLUX3, 8192, {"steps": 28, "width": 1152})
    assert (custom.steps, custom.width, custom.height) == (28, 1152, TIERS[0][1].height)
    assert custom.name.endswith("+settings")
    assert choose(FLUX3, 8192, {"enabled": False}) is PLAIN
    assert choose(FLUX3, 8192, {"steps": "x", "width": -3}) == TIERS[0][1]          # nonsense is ignored


def test_a_size_asked_by_the_person_wins():
    preset = TIERS[0][1]
    assert preset.size(1024, 576) == (1024, 576)
    assert preset.size(None, None) == (preset.width, preset.height)
