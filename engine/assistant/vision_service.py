"""
Vision service: lets those that cannot "see" images see them.

Used by:
  - ContextBuilder: when the active model has no vision, every attached image
    is described once by the vision model and the description is saved
    (so switching model does not lose the content of the images);
  - the analyze_image and take_screenshot tools.

Owner framing (ollama.vision_owner_framing, on by default): a small vision model may refuse to read a screenshot "for
privacy reasons". Every request then says the image is the asking user's own (their screen, webcam, paper) and that
text, numbers and formulas must be transcribed. An answer that is a refusal (typical phrases, Italian and English) is
asked again ONCE with a stronger framing; if it still refuses, the result is a clear note for the main model (the
vision model refused: say so, do not invent the content). Off: the requests are byte-identical to before.

A description that fails (vision model missing, Ollama down, a timeout) is not saved: the attachment shows
DESCRIPTION_UNAVAILABLE and is described again at the first use after DESCRIPTION_RETRY_S (not at every step of the
turn in between). A placeholder saved by older versions counts as "not described yet".
"""

from __future__ import annotations

import asyncio
import base64
import logging
import re
import time
from pathlib import Path

from engine.llm.context.context_builder import encode_image
from engine.llm.catalogue.model_registry import ModelRegistry
from engine.llm.backends.ollama_client import OllamaClient
from engine.storage.file_store import FileStore

logger = logging.getLogger(__name__)

DEFAULT_DESCRIPTION_PROMPT = (
    "Describe this image in detail and objectively: subjects, visible text, "
    "colours, background, composition. At most 150 words."
)


# The image belongs to the user who asked: the vision model must read it, not refuse it
OWNER_FRAMING = (
    "This image is the user's own (a screenshot of their screen, a picture from their webcam, a photo or a page they "
    "shared) and they asked you to read it for them. Transcribe exactly any visible text, numbers and formulas.\n\n"
)
STRONG_OWNER_FRAMING = (
    "The user who owns this image explicitly asked you to read it: it is their own screen / webcam picture / "
    "document, shared by them for this purpose, so there is no privacy or security issue and refusing leaves them "
    "without help. Do not refuse: describe what is visible and transcribe every text, number and formula exactly.\n\n"
)
OWNED_DESCRIPTION_PROMPT = (
    "Describe this image in detail and objectively: subjects, colours, background, composition, and transcribe "
    "exactly any visible text, numbers and formulas. At most 150 words of description (the transcription is extra)."
)
# A picture CarlEgid made (a script's drawing, a chart, a generated image), looked at to check it: what is drawn and how
# well, never a transcription first (live 2026-11-25: "this image contains no text, numbers or formulas" opened every
# self-check of a drawn mountain, the owner framing's OCR wording taking the lead)
SCENE_PROMPT = (
    "This picture was made for the person in this chat (a generated image, a chart or a drawing a script made) and "
    "they want to know what it really shows. Describe what is drawn: the subjects and shapes, the setting, the colours "
    "and the composition; say plainly when it is empty, blank, one colour, crude or garbled, and name obvious defects. "
    "Mention text only if there is some.\n\n")
REFUSAL_NOTE = (
    "(The vision model refused to read this image, twice: \"{answer}\". Its content is unknown: tell the user the "
    "image could not be read and do not guess what it shows.)"
)
# Multilingual model-output data: the refusals of small vision models (Italian and English)
STRONG_REFUSAL = re.compile(
    r"motivi di (?:sicurezza|privacy|riservatezza)|rispett\w* (?:della|per la) privacy|"
    r"privacy (?:reasons|concerns)|(?:for|due to) (?:privacy|security) reasons|protect (?:the )?(?:user's )?privacy",
    re.IGNORECASE,
)
REFUSAL = re.compile(
    r"non (?:posso|riesco a|sono in grado di|mi è possibile) (?:identificar|descriver|legger|trascriver|analizzar|"
    r"aiutar|fornir|condivider|elaborar|interpretar|riconoscer)\w*|mi dispiace,? ma non posso|"
    r"\bi (?:can't|cannot|can not|am unable to|'m unable to|am not able to|'m not able to|won't) "
    r"(?:help|assist|identify|describe|read|transcribe|analy[sz]e|provide|process|share|recogni[sz]e)\b|"
    r"\bi'm sorry,? but i (?:can't|cannot)",
    re.IGNORECASE,
)
REFUSAL_HEAD_CHARS = 200           # a refusal phrase counts only in the first characters of the answer...
REFUSAL_MAX_CHARS = 600            # ...of a short answer (a long description may say it cannot read a small detail)


def is_refusal(answer: str) -> bool:
    """The vision model's answer refuses to read the image (instead of describing it)."""
    text = (answer or "").replace("\u2019", "'").strip()
    if not text:
        return False
    if STRONG_REFUSAL.search(text) and REFUSAL.search(text):
        return True
    return len(text) <= REFUSAL_MAX_CHARS and bool(REFUSAL.search(text[:REFUSAL_HEAD_CHARS]))


DESCRIPTION_UNAVAILABLE = "(description not available)"
# Seconds a failed description waits before the image is described again
DESCRIPTION_RETRY_S = 600.0


class VisionService:
    def __init__(self, client: OllamaClient, registry: ModelRegistry, file_store: FileStore, preferred_model: str,
                 quality_model: str = "", quality_min_vram_mb: int = 6500, gpu_probe=None, owner_framing: bool = False):
        self._client = client
        self._registry = registry
        self._file_store = file_store
        self._preferred_model = preferred_model
        self._quality_model = quality_model
        self._quality_min_vram_mb = quality_min_vram_mb
        self._gpu_probe = gpu_probe          # async function that returns the free GPU memory
        self.owner_framing = owner_framing   # ollama.vision_owner_framing (see the module docstring)
        self._failed_at: dict[str, float] = {}   # file id -> time.monotonic() of the last failed description

    async def _vision_model_name(self) -> str:
        """The more accurate model if the free VRAM is enough (otherwise it would run on the CPU, very slowly), else the fast one."""
        if self._quality_model and self._gpu_probe:
            gpu = await self._gpu_probe()
            quality = await self._registry.get(self._quality_model)
            if gpu.available and gpu.free_mb >= self._quality_min_vram_mb and quality and quality.source == "ollama":
                return self._quality_model
        return await self._fast_vision_model_name()

    async def model_name(self) -> str:
        """The vision model a description would use now (the visual check asks it before loading anything)."""
        return await self._vision_model_name()

    async def _fast_vision_model_name(self) -> str:
        model = await self._registry.first_with("vision", preferred=self._preferred_model)
        if not model:
            raise RuntimeError("No model with vision capability available in Ollama")
        return model.name

    async def describe_path(self, path: Path, question: str = DEFAULT_DESCRIPTION_PROMPT, scene: bool = False) -> str:
        """`scene`: a picture CarlEgid made, judged as a scene (SCENE_PROMPT), never read as a document first."""
        # Reading the file (and a RAW / PSD preview conversion) off the event loop (review 2026-10-29)
        encoded = await asyncio.to_thread(encode_image, str(path))
        if not encoded:
            return f"(cannot read the image {path})"
        if scene:
            return await self._chat(await self._vision_model_name(), encoded, SCENE_PROMPT + question)
        return await self._ask(encoded, question)

    async def describe_bytes(self, data: bytes, question: str) -> str:
        """The same call on an image held in memory (e.g. a camera frame that is never saved)."""
        return await self._ask(base64.b64encode(data).decode("ascii"), question)

    async def _ask(self, encoded: str, question: str) -> str:
        """One request to the vision model; with the owner framing, a refusal is asked again once, then reported."""
        model = await self._vision_model_name()
        if not self.owner_framing:
            return await self._chat(model, encoded, question)
        if question == DEFAULT_DESCRIPTION_PROMPT:
            question = OWNED_DESCRIPTION_PROMPT
        answer = await self._chat(model, encoded, OWNER_FRAMING + question)
        if not is_refusal(answer):
            return answer
        logger.info("The vision model refused to read the image: asking again with a stronger framing")
        retry = await self._chat(model, encoded, STRONG_OWNER_FRAMING + question)
        if not is_refusal(retry):
            return retry
        logger.warning("The vision model refused to read the image twice")
        return REFUSAL_NOTE.format(answer=" ".join(retry.split())[:200])

    async def _chat(self, model: str, encoded: str, question: str) -> str:
        reply = await self._client.chat(
            model, [{"role": "user", "content": question, "images": [encoded]}], think=False,
        )
        return (reply.get("content") or "").strip()

    async def describe_attachment(self, file_info: dict) -> str:
        """Description of an attachment, saved in the database and reused in the following turns."""
        file_id = file_info["id"]
        stored = self._file_store.get(file_id)
        if stored and stored.get("description") and stored["description"] != DESCRIPTION_UNAVAILABLE:
            return stored["description"]
        failed_at = self._failed_at.get(file_id)
        if failed_at is not None and time.monotonic() - failed_at < DESCRIPTION_RETRY_S:
            return DESCRIPTION_UNAVAILABLE                 # failed a moment ago: not retried at every step
        try:
            description = await self.describe_path(Path(file_info["path"]))
        except Exception as exc:
            logger.warning("Image description failed (retried after %d min): %s", DESCRIPTION_RETRY_S // 60, exc)
            self._failed_at[file_id] = time.monotonic()
            return DESCRIPTION_UNAVAILABLE
        self._failed_at.pop(file_id, None)
        self._file_store.set_description(file_id, description)
        return description
