"""The photo prompt (photo_prompt.py): the 3D / render / CGI words replaced or removed, the photography words added, the
person's content kept as written, and nothing changed twice."""

from __future__ import annotations

import re

import pytest

from engine.tools.media.photo_prompt import cleaned, photo_prompt

NOT_PHOTO = re.compile(r"\b(?:3-?d|render\w*|cgi|octane|unreal engine|artstation|illustration|digital art|"
                       r"stylized|cartoon style)\b", re.IGNORECASE)
MODEL_PROMPTS = [
    ("3D realistic portrait of a woman with long brown hair at a piano, octane render, trending on artstation",
     "portrait of a woman with long brown hair at a piano"),
    ("a 3D render of a red sports car on a mountain road, unreal engine 5, ray tracing",
     "of a red sports car on a mountain road"),
    ("An illustration of a lighthouse at dusk, digital art, stylized", "of a lighthouse at dusk"),
    ("hyperrealistic 3D render of an old man reading, smooth skin, cinematic lighting", "of an old man reading"),
    ("portrait of a man, 3D, CGI, highly detailed", "portrait of a man"),
    ("woman cycling on a countryside road in cartoon style", "woman cycling on a countryside road"),
]


@pytest.mark.parametrize("prompt, content", MODEL_PROMPTS)
def test_the_non_photo_words_go_the_content_stays(prompt, content):
    fixed = photo_prompt(prompt)
    assert not NOT_PHOTO.search(fixed), fixed
    assert content in fixed
    for words in ("photograph", "50mm lens", "natural light", "shallow depth of field", "real materials"):
        assert words in fixed
    assert photo_prompt(fixed) == fixed                     # idempotent


def test_the_approved_prompt_keeps_its_own_words():
    approved = ("A candid photorealistic photograph of the woman from image 1 sitting at a piano in a cozy sunlit "
                "living room, composing music, her hands on the keys, warm natural light, 50mm lens, shallow depth "
                "of field")
    fixed = photo_prompt(approved)
    assert fixed.startswith(approved + ", ")                # only what it lacks is added
    assert fixed.count("lens") == 1 and fixed.count("depth of field") == 1 and "visible pores" in fixed


def test_a_person_gets_skin_a_thing_does_not():
    assert "visible pores" in photo_prompt("a woman reading in a cafe")
    assert "visible pores" not in photo_prompt("a red sports car on a mountain road")
    assert "visible pores" in photo_prompt("me painting by a window", person=True)      # a picture of herself


def test_content_words_that_look_like_style_are_kept():
    assert "3D printer" in photo_prompt("a photo of a 3D printer on a desk")
    assert "painting a wall" in photo_prompt("a man painting a wall")
    assert "fashion model" in photo_prompt("a fashion model, studio")
    assert cleaned("a cat on a sofa") == "a cat on a sofa"


def test_an_edit_keeps_its_framing():
    fixed = photo_prompt("same photo, sunset sky, warm light", edit=True)
    assert fixed.startswith("same photo, sunset sky, warm light")
    assert "lens" not in fixed and "depth of field" not in fixed and "real materials" in fixed
