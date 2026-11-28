"""
Vision owner framing (engine/assistant/vision_service.py, ollama.vision_owner_framing):

  - every request says the image is the asking user's own and asks to transcribe text, numbers and formulas (the
    default description prompt too);
  - a refusal ("per motivi di sicurezza e rispetto della privacy", "I can't help with identifying...") is asked
    again ONCE with a stronger framing; a second refusal returns a clear note for the main model;
  - a long description that only says it cannot read a small detail is not a refusal;
  - off (the constructor default): the request is byte-identical to before, no retry.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.assistant import vision_service as vs

REFUSAL_IT = ("Non posso identificare contenuti specifici su immagini che potrebbero contenere informazioni "
              "personali, per motivi di sicurezza e rispetto della privacy.")


class FakeClient:
    def __init__(self, replies):
        self.replies = list(replies)
        self.requests: list[list[dict]] = []

    async def chat(self, model, messages, **kwargs):
        self.requests.append(messages)
        return {"content": self.replies.pop(0) if self.replies else "ok"}


class FakeRegistry:
    async def first_with(self, capability, preferred=None):
        return SimpleNamespace(name="m-vision")


def service(replies, owner_framing=True):
    client = FakeClient(replies)
    return vs.VisionService(client, FakeRegistry(), file_store=None, preferred_model="m-vision",
                            owner_framing=owner_framing), client


@pytest.fixture
def image(tmp_path):
    path = tmp_path / "screen.png"
    path.write_bytes(b"\x89PNG\r\n\x1a\nfake")
    return path


@pytest.mark.parametrize("answer", [
    REFUSAL_IT,
    "Mi dispiace, ma non posso aiutarti con questa immagine.",
    "I'm sorry, but I can't help with identifying the content of this image.",
    "I cannot transcribe this document for privacy reasons.",
])
def test_refusals(answer):
    assert vs.is_refusal(answer)


@pytest.mark.parametrize("answer", [
    "The screenshot shows a terminal with the text: x = 3 + 4.",
    "Lo schermo mostra la formula E = mc^2 su una lavagna.",
    "A spreadsheet with three columns (Name, Age, City) and ten rows of data. " * 10
    + "I cannot read the small footnote in the corner.",
    "",
])
def test_not_refusals(answer):
    assert not vs.is_refusal(answer)


def test_framing_on_every_request(image):
    vision, client = service(["The screen shows: 2 + 2 = 4"])
    assert asyncio.run(vision.describe_path(image)) == "The screen shows: 2 + 2 = 4"
    sent = client.requests[0][0]["content"]
    assert sent == vs.OWNER_FRAMING + vs.OWNED_DESCRIPTION_PROMPT and "formulas" in sent
    vision, client = service(["Testo: ciao"])
    asyncio.run(vision.describe_bytes(b"frame", "Read the text"))
    assert client.requests[0][0]["content"] == vs.OWNER_FRAMING + "Read the text"


def test_refusal_is_retried_once_with_the_stronger_framing(image):
    vision, client = service([REFUSAL_IT, "Sullo schermo: x^2 + y^2 = 1"])
    assert asyncio.run(vision.describe_path(image, "Trascrivi la formula")) == "Sullo schermo: x^2 + y^2 = 1"
    assert [r[0]["content"] for r in client.requests] == [vs.OWNER_FRAMING + "Trascrivi la formula",
                                                          vs.STRONG_OWNER_FRAMING + "Trascrivi la formula"]


def test_second_refusal_returns_a_clear_note(image):
    vision, client = service([REFUSAL_IT, REFUSAL_IT, "never asked"])
    answer = asyncio.run(vision.describe_path(image))
    assert len(client.requests) == 2
    assert answer.startswith("(The vision model refused to read this image") and "do not guess" in answer
    assert "privacy" in answer


def test_off_is_byte_identical(image):
    vision, client = service([REFUSAL_IT, "x"], owner_framing=False)
    assert asyncio.run(vision.describe_path(image)) == REFUSAL_IT       # no retry, the answer as before
    assert len(client.requests) == 1
    assert client.requests[0][0]["content"] == vs.DEFAULT_DESCRIPTION_PROMPT


def test_services_pass_the_setting():
    from engine.core.settings import OllamaSettings
    assert OllamaSettings().vision_owner_framing is True


def test_describe_path_encodes_the_image_off_the_event_loop(image, monkeypatch):
    """Review 2026-10-29: encode_image (file read, photo preview conversion) ran synchronously on the loop."""
    import threading

    threads = []
    real = vs.encode_image
    monkeypatch.setattr(vs, "encode_image", lambda path: threads.append(threading.current_thread()) or real(path))
    vision, _ = service(["The screen shows: 2 + 2 = 4"])
    assert asyncio.run(vision.describe_path(image)) == "The screen shows: 2 + 2 = 4"
    assert threads and threads[0] is not threading.main_thread()
