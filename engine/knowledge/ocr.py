"""
OCR while indexing: text for scanned PDFs (pages without a text layer) and for images of documents.

Engines, detected and never installed:
  granite_docling  Granite-Docling v2 (engine/knowledge/granite_docling.py, off by default): the best reading of hard
              pages (tables kept as Markdown tables, formulas, layout), first in auto when knowledge.granite_docling is
              on, or chosen alone with knowledge.ocr: granite_docling; when it cannot run, the order below (logged once)
  tesseract   the `tesseract` program, when installed (fast, local, CPU): every installed language is used
  vision      the installed vision model (engine/assistant/vision_service.py, same prompt as the ocr_document tool),
              only when it fits next to the loaded models: indexing must never evict the main model
              (engine/llm/residency/residency.py); a page budget per indexing run keeps a folder of photos from taking hours
  none        the file is recorded as "waiting for OCR" and retried at the next indexing; the Documents panel
              tells the user how to install Tesseract

Scanned PDF pages are rendered with `pdftoppm` (poppler), the same program the ocr_document tool uses.
"""

from __future__ import annotations

import asyncio
import logging
import re
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from engine.core.platform import spawn
from engine.core.platform.program_paths import which
from engine.knowledge.loaders.ebooks import COMIC_EXTENSIONS, comic_page_images
from engine.tools.files.ocr import IMAGE_EXTENSIONS, PDF_RENDER_DPI, TRANSCRIBE_PROMPT

logger = logging.getLogger(__name__)

TESSERACT_TIMEOUT_S = 180
RENDER_TIMEOUT_S = 300
MAX_TESSERACT_LANGUAGES = 4
MIN_OCR_CHARS = 20                        # less than this is noise (a photo without text)
# Preferred order when many languages are installed (the first ones of this list that exist are used)
LANGUAGE_PRIORITY = ["eng", "ita", "fra", "deu", "spa", "por", "rus", "chi_sim", "jpn"]

TESSERACT, VISION, GRANITE = "tesseract", "vision", "granite_docling"
# OCR status of a file (knowledge_files.ocr_status)
OCR_DONE = "done"
OCR_MISSING = "missing"                   # no OCR engine on this machine: retried when one appears
OCR_PENDING = "pending"                   # an engine exists but was not usable now (budget, residency): retried


@dataclass
class OcrEngine:
    name: str | None                      # granite_docling | tesseract | vision | None
    reason: str = ""                      # why none is usable (English, logs and status)
    deferred: bool = False                # an engine exists but cannot run now (it would evict the main model)


def _linux_distro() -> str:
    try:
        text = Path("/etc/os-release").read_text(encoding="utf-8")
    except OSError:
        return ""
    return " ".join(re.findall(r"^ID(?:_LIKE)?=\"?([^\"\n]+)", text, re.MULTILINE))


def install_hint(program: str = "tesseract") -> str:
    """The command (or the instruction) that installs Tesseract or poppler on this system. CarlEgid never runs it."""
    packages = {"tesseract": ("tesseract-ocr", "tesseract", "tesseract", "tesseract"),
                "pdftoppm": ("poppler-utils", "poppler-utils", "poppler", "poppler")}[program]
    if sys.platform == "darwin":
        return f"brew install {packages[3]}"
    if sys.platform.startswith("win"):
        return ("winget install UB-Mannheim.TesseractOCR" if program == "tesseract"
                else "install poppler for Windows and add its bin folder to PATH")
    distro = _linux_distro()
    for keys, command in ((("debian", "ubuntu"), f"sudo apt install {packages[0]}"),
                          (("fedora", "rhel", "centos"), f"sudo dnf install {packages[1]}"),
                          (("arch",), f"sudo pacman -S {packages[2]}"), (("suse",), f"sudo zypper install {packages[1]}")):
        if any(key in distro for key in keys):
            return command
    return f"install the '{packages[0]}' package of your distribution"


def tesseract_program() -> str | None:
    return which("tesseract")


_LANGUAGES: dict[str, list[str]] = {}


async def tesseract_languages(program: str) -> list[str]:
    """Installed language packs (cached), ordered by LANGUAGE_PRIORITY, at most MAX_TESSERACT_LANGUAGES."""
    if program in _LANGUAGES:
        return _LANGUAGES[program]
    languages: list[str] = []
    try:
        process = await spawn.start(program, "--list-langs", stdout=asyncio.subprocess.PIPE,      # off the loop
                                    stderr=asyncio.subprocess.STDOUT)
        try:
            output, _ = await asyncio.wait_for(process.communicate(), 30)
        except asyncio.TimeoutError:
            process.kill()                    # never left running behind the indexing
            await process.wait()
            raise
        installed = [line.strip() for line in output.decode("utf-8", "replace").splitlines()[1:]
                     if line.strip() and line.strip() != "osd" and " " not in line.strip()]
        languages = [code for code in LANGUAGE_PRIORITY if code in installed]
        languages += [code for code in installed if code not in languages]
    except (OSError, asyncio.TimeoutError) as exc:
        logger.info("Tesseract languages not read: %s", exc)
    _LANGUAGES[program] = languages[:MAX_TESSERACT_LANGUAGES]
    return _LANGUAGES[program]


async def _run(command: list[str], timeout_s: float) -> tuple[int, str]:
    # spawn.start (PERF1): every scanned page is a pdftoppm and a tesseract; uvloop's fork on the loop held it ~40 ms
    # each at 1 GB of engine
    process = await spawn.start(*command, stdout=asyncio.subprocess.PIPE,
                                stderr=asyncio.subprocess.PIPE, start_new_session=True)
    try:
        output, errors = await asyncio.wait_for(process.communicate(), timeout_s)
    except asyncio.TimeoutError:
        process.kill()
        await process.wait()
        return -1, "timeout"
    except asyncio.CancelledError:
        if process.returncode is None:
            process.kill()                   # indexing stopped: its own session would otherwise keep it running
            await asyncio.shield(process.wait())         # reaped now (no loop child watcher behind spawn.start)
        raise
    text = output.decode("utf-8", "replace") if process.returncode == 0 else errors.decode("utf-8", "replace")
    return process.returncode or 0, text


async def tesseract_image(program: str, image: Path, languages: list[str]) -> str:
    command = [program, str(image), "stdout"]
    if languages:
        command += ["-l", "+".join(languages)]
    code, text = await _run(command, TESSERACT_TIMEOUT_S)
    if code != 0:
        raise RuntimeError(f"tesseract failed: {text[-300:]}")
    return text.strip()


async def render_pdf_page(pdf: Path, page: int, folder: Path) -> Path | None:
    """One page of a PDF as a PNG (None when pdftoppm is missing or fails)."""
    program = which("pdftoppm")
    if not program:
        return None
    prefix = folder / f"page{page}"
    code, text = await _run([program, "-r", PDF_RENDER_DPI, "-png", "-f", str(page), "-l", str(page), "-singlefile",
                             str(pdf), str(prefix)], RENDER_TIMEOUT_S)
    target = prefix.with_suffix(".png")
    if code != 0 or not target.is_file():
        logger.info("Page %d of %s not rendered: %s", page, pdf, text[-200:])
        return None
    return target


class DocumentOcr:
    """OCR engine choice and page budget of ONE indexing run."""

    def __init__(self, mode: str = "auto", vision=None, residency=None, vision_page_budget: int = 40,
                 granite: bool = False):
        self.mode = mode if mode in ("auto", "tesseract", "vision", "off", GRANITE) else "auto"
        self._vision = vision
        self._residency = residency
        self.vision_budget = max(0, int(vision_page_budget))
        self._engine: OcrEngine | None = None
        self._granite = granite                   # knowledge.granite_docling: auto tries it first
        self._granite_failed = False              # it could not run in this indexing run: the usual order instead
        self.unread: list[int] = []               # the pages the last read() was asked for and could not read

    @property
    def _granite_allowed(self) -> bool:
        return not self._granite_failed and (self.mode == GRANITE or (self.mode == "auto" and self._granite))

    @staticmethod
    def _granite_worker():
        """The Granite-Docling worker when it can run here (else None, logged once; the check takes seconds once)."""
        from engine.knowledge import granite_docling

        return granite_docling.worker_for()

    @property
    def enabled(self) -> bool:
        return self.mode != "off"

    async def _vision_model(self) -> str | None:
        finder = getattr(self._vision, "_fast_vision_model_name", None)
        if finder is None:
            return None
        try:
            return await finder()
        except Exception:
            return None

    async def engine(self) -> OcrEngine:
        """The engine usable now (decided once per indexing run)."""
        if self._engine is not None:
            return self._engine
        if not self.enabled:
            self._engine = OcrEngine(None, "OCR disabled in the settings")
        elif self._granite_allowed and await asyncio.to_thread(self._granite_worker) is not None:
            self._engine = OcrEngine(GRANITE)
        elif self.mode in ("auto", "tesseract", GRANITE) and tesseract_program():
            self._engine = OcrEngine(TESSERACT)
        elif self.mode in ("auto", "vision", GRANITE) and self._vision is not None:
            model = await self._vision_model()
            fits = model is not None and (self._residency is None or await self._residency.fits_alongside(model))
            if fits:
                self._engine = OcrEngine(VISION)
            elif model is None:
                self._engine = OcrEngine(None, "Tesseract is not installed and no vision model is installed")
            else:
                self._engine = OcrEngine(None, f"{model} would evict the loaded model", deferred=True)
        else:
            self._engine = OcrEngine(None, "Tesseract is not installed")
        return self._engine

    async def _vision_still_fits(self) -> bool:
        """A turn may have started (another model loaded) since the engine was chosen: never evict it."""
        if self._residency is None:
            return True
        model = await self._vision_model()
        return model is not None and await self._residency.fits_alongside(model)

    async def _without_granite(self, reason: str) -> OcrEngine:
        """Granite-Docling failed: the rest of this run reads with the usual order (said once)."""
        from engine.knowledge import granite_docling

        granite_docling.log_once(reason or "the Granite-Docling worker failed")
        self._granite_failed, self._engine = True, None
        return await self.engine()

    async def _read_image(self, engine: str, image: Path) -> str:
        if engine == GRANITE:
            from engine.knowledge import granite_docling

            return await asyncio.to_thread(granite_docling.worker_for().page_markdown, image)
        if engine == TESSERACT:
            program = tesseract_program()
            return await tesseract_image(program, image, await tesseract_languages(program))
        self.vision_budget -= 1
        return await self._vision.describe_path(image, TRANSCRIBE_PROMPT)

    async def read(self, path: Path, pages: list[int] | None = None) -> tuple[dict[int, str], str]:
        """
        Text of an image (key 1) or of the given PDF pages. Returns (texts by page, status): status is OCR_DONE,
        OCR_MISSING (no engine) or OCR_PENDING (the vision budget ran out: the rest at the next indexing). The pages
        left, whatever the status, are in self.unread.
        """
        self.unread = list(pages or [1])
        engine = await self.engine()
        if engine.name is None:
            return {}, OCR_PENDING if engine.deferred else OCR_MISSING
        texts: dict[int, str] = {}
        is_pdf = path.suffix.lower() == ".pdf"
        is_comic = path.suffix.lower() in COMIC_EXTENSIONS
        # Only an image file is read whole: a DjVu or XPS file is not an image an OCR engine can open
        wanted = pages if renders_pages(path) else [1] if is_image(path) else []
        with tempfile.TemporaryDirectory(prefix="carlegid-index-ocr-") as tmp:
            # Comics (cbz / cbr / cb7 / cbt): the page images, safely extracted once (engine/knowledge/loaders/ebooks.py)
            comic_pages = await asyncio.to_thread(comic_page_images, path, Path(tmp)) if is_comic and wanted else []
            for page in wanted or []:
                if engine.name == VISION and (self.vision_budget <= 0 or not await self._vision_still_fits()):
                    return texts, OCR_PENDING
                if is_comic:
                    if page > len(comic_pages):
                        continue
                    image = comic_pages[page - 1]
                else:
                    image = await render_pdf_page(path, page, Path(tmp)) if is_pdf else path
                if image is None:
                    if not which("pdftoppm"):
                        return texts, OCR_MISSING
                    continue                  # this page could not be rendered (logged): the next ones still can
                try:
                    text = await self._read_image(engine.name, image)
                except Exception as exc:
                    if engine.name != GRANITE:
                        logger.info("OCR of %s (page %d) failed: %s", path, page, exc)
                        continue
                    engine = await self._without_granite(str(exc))
                    if engine.name is None:
                        return texts, OCR_PENDING if engine.deferred else OCR_MISSING
                    try:
                        text = await self._read_image(engine.name, image)
                    except Exception as again:
                        logger.info("OCR of %s (page %d) failed: %s", path, page, again)
                        continue
                self.unread.remove(page)
                if len(text.strip()) >= MIN_OCR_CHARS:
                    texts[page] = text.strip()
        return texts, OCR_DONE


# Images indexed through OCR (animated GIFs are left out)
INDEXED_IMAGE_EXTENSIONS = IMAGE_EXTENSIONS - {".gif"}


def is_image(path: Path) -> bool:
    return path.suffix.lower() in INDEXED_IMAGE_EXTENSIONS


def renders_pages(path: Path) -> bool:
    """Whether OCR can read this file's pages one by one: PDF pages (pdftoppm) and comic page images."""
    return path.suffix.lower() == ".pdf" or path.suffix.lower() in COMIC_EXTENSIONS


def missing_programs(pdf_pages_waiting: bool) -> list[tuple[str, str]]:
    """(program, install command) of what would let the waiting files be read: Tesseract, and poppler for PDFs."""
    missing = []
    if not tesseract_program():
        missing.append(("Tesseract", install_hint("tesseract")))
    if pdf_pages_waiting and not which("pdftoppm"):
        missing.append(("poppler (pdftoppm)", install_hint("pdftoppm")))
    return missing
