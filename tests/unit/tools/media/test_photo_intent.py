"""A photo request recognised deterministically (photo_intent.py; the owner, 2026-11-25): the nine interface languages,
Italian first, the other media as negatives, a denied medium as a wish for a real picture."""

from __future__ import annotations

import pytest

from engine.tools.media.photo_intent import cues, verdict, wants_photo

PHOTO = [
    # it
    "fammi una foto di te al mare", "mandami una fotografia del tramonto", "un'immagine fotorealistica di un gatto",
    "voglio un'immagine realistica di una cucina", "fai un selfie al parco", "uno scatto di te in montagna",
    "una foto, non un disegno", "non in 3D, fammi una foto vera", "un ritratto iperrealistico di un anziano",
    "una foto di un pittore che dipinge", "fammi un'immagine, ma niente cartoni animati",
    # en
    "take a photo of yourself at the beach", "a photograph of a lighthouse at dusk", "a photorealistic portrait",
    "give me a realistic picture of a beach", "a lifelike image of a horse", "a selfie of you in Rome",
    "a photo of a woman painting a wall", "a picture, not a cartoon",
    # other languages
    "una fotografía de un perro", "une photo de moi à Paris", "eine realistische Aufnahme eines Hauses",
    "ein Foto von dir", "uma foto de você na praia", "фото кота на диване", "реалистичный портрет женщины",
    "一张逼真的照片", "给我拍一张照片", "写真を撮って", "イラストじゃなくて写真で",
]
OTHER = [
    # it
    "disegnami un gatto", "un'illustrazione di un drago", "un ritratto in stile cartoon", "dipingi un tramonto",
    "un render 3D di una casa", "un acquerello di Venezia", "fammi un fumetto", "un logo per la mia azienda",
    "un'immagine in pixel art", "non una foto ma un disegno",
    # en
    "draw me a cat", "a 3D render of a car", "an anime style girl", "a watercolor of a lake", "a sketch of a tree",
    "an oil painting of a ship", "3D realistic portrait of a woman", "a cartoon dog",
    # other languages
    "dibújame un gato", "dessine-moi un mouton", "zeichne einen Hund", "um desenho de um cão", "нарисуй кота",
    "画一只猫", "卡通风格的狗", "猫のイラストを描いて", "アニメ風の女の子",
]
SILENT = ["fammi vedere come sei", "un'immagine di un gatto", "renderla più luminosa", "a picture of a cat",
          "un mare con le anime perse", "hai fatto le scartoffie?"]


@pytest.mark.parametrize("text", PHOTO)
def test_photo_requests(text):
    assert verdict(text) is True, cues(text)


@pytest.mark.parametrize("text", OTHER)
def test_other_media_are_not_photos(text):
    assert verdict(text) is False, cues(text)


@pytest.mark.parametrize("text", SILENT)
def test_silent_requests_say_nothing(text):
    assert verdict(text) is None, cues(text)


def test_the_request_decides_before_the_person_and_the_prompt():
    # last night's case: a photo asked, the model wrote 3D words
    assert wants_photo("fammi una foto di te", "3D realistic portrait of a woman", of_self=True)
    assert wants_photo("fammi una foto di te", "3D realistic portrait of a woman")
    # a picture of the person herself is a photo unless another medium is asked
    assert wants_photo("fammi vedere come sei", "3D realistic portrait of a woman", of_self=True)
    assert not wants_photo("disegnami come sei", "a portrait photo", of_self=True)
    # nothing in the request: the model's own prompt
    assert wants_photo("", "a photo of a cat on a sofa")
    assert not wants_photo("", "a 3D realistic photo of a cat")
    assert not wants_photo("un gatto", "a cat on a sofa")
    assert not wants_photo("", "")
