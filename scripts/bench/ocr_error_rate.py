"""
Error rate of ocr_document (engine/tools/files/ocr.py) on pages whose text is known (TODO_LIST F089).

Renders a small set of pages with PIL and the system fonts (Italian accents, a 3-column table, a two-column layout,
digits and symbols, a page rotated 5 degrees, a blurred page, a low-contrast page, a blank page), runs the engine's own
OcrDocumentTool on each in accurate mode (the engine's VisionService on the local Ollama, no live engine) and scores
the saved text against the known one:

  CER / WER        Levenshtein distance over characters / words, divided by the reference length, after a light
                   normalisation (Unicode NFC, Markdown emphasis, headings and table rule lines removed, table pipes
                   read as spaces, whitespace collapsed; case and accents kept)
  table rows       the reference rows whose cells all come back, in order, on one line of the output
  unreadable mark  the blank page must come back marked; no page with text may be marked

    python scripts/bench/ocr_error_rate.py --model qwen3.5:4b [--keep-alive 30m] [--unload] [--json out.json]
    python scripts/bench/ocr_error_rate.py --render-only DIR      # only the page images and their reference texts

Fast mode (RapidOCR) is not measured here when the rapidocr package is missing from the engine's Python. Each page runs
under the benches' live-chat guard (scripts/bench/live_chat_guard.py): it waits while someone chats on the live
CarlEgid, and a page a live chat overlapped (it shared the GPU) is read again, never counted.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import shutil
import sys
import tempfile
import time
import unicodedata
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(1, str(ROOT / "scripts" / "bench"))

from live_chat_guard import bench_guard  # noqa: E402  (scripts/bench)

PAGE_SIZE = (1240, 1754)            # A4 at 150 dpi
MARGIN = 90
FONT_SIZE = 30
FONT_FILES = ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
              "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf")

ACCENTS = ("Perché è così difficile trovare un caffè aperto a Forlì il lunedì?",
           "Già, però l'età media della città è più alta: cioè la virtù sta nel mezzo.",
           "Poi andò a Cefalù e comprò tre bignè, un babà e un ragù già pronto.",
           "Sarà vero che perciò nessuno dà più retta a ciò che si dice qua e là?",
           "È l'unità di misura più usata: perché non è affatto così ovvia.")
TABLE = (("Articolo", "Quantità", "Prezzo"),
         ("Caffè macinato", "2", "7,40"),
         ("Tè verde", "1", "3,15"),
         ("Pane integrale", "3", "4,50"),
         ("Olio extravergine", "1", "12,90"),
         ("Totale", "7", "27,95"))
LEFT_COLUMN = ("La prima colonna parla del", "tempo: a marzo piove spesso", "e le giornate si allungano",
               "piano piano fino a giugno.")
RIGHT_COLUMN = ("La seconda colonna invece", "parla del mare: d'estate la", "costa è piena di turisti",
                "fino alla fine di agosto.")
SYMBOLS = ("IBAN IT60 X054 2811 1010 0000 0123 456",
           "Tel. +39 011 555-0199   Fax (02) 4455 6677",
           "Totale: € 1.234,56 (IVA 22%) - sconto 5,5%",
           "x² + y² = r²   α ≥ 0,5 ± 0,01   Δt ≤ 3 ms",
           "Email: info@example.org   Codice: A7#Q-9/3*K",
           "Data: 01/12/2026 ore 14:35   Rif. n° 4021/B")
ROTATED = ("Questa pagina è stata acquisita storta di cinque gradi.",
           "Il testo deve comunque essere letto riga per riga,",
           "senza saltare né ripetere alcuna parola: è un test.")
BLURRED = ("Una fotocopia sfocata rende le lettere meno nitide.",
           "Le parole brevi come è, sì, già e più sono le più difficili.",
           "Il numero di protocollo è 2026/0458 del 30 novembre.")
FAINT = ("Una stampa sbiadita con il toner quasi finito.",
         "Il contrasto è basso ma il testo resta leggibile:",
         "scadenza della bolletta il 15 gennaio, importo € 86,30.")

TABLE_RULE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


# --------------------------------------------------------------------------- #
# Scoring (pure functions: tests/tooling/test_ocr_error_rate.py)
# --------------------------------------------------------------------------- #

def levenshtein(a, b) -> int:
    """Edit distance between two sequences (characters or words)."""
    if len(a) < len(b):
        a, b = b, a
    previous = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        current = [i]
        for j, y in enumerate(b, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (x != y)))
        previous = current
    return previous[-1]


def normalise(text: str) -> str:
    """The text compared: NFC, Markdown table rules / emphasis / headings out, pipes as spaces, whitespace collapsed."""
    lines = []
    for line in unicodedata.normalize("NFC", text or "").splitlines():
        if TABLE_RULE.match(line):
            continue
        line = re.sub(r"^\s*#{1,6}\s+", "", line)
        line = line.replace("**", "").replace("__", "").replace("`", "").replace("|", " ")
        lines.append(line)
    return " ".join(" ".join(lines).split())


def error_rates(reference: str, hypothesis: str) -> dict:
    ref, hyp = normalise(reference), normalise(hypothesis)
    ref_words, hyp_words = ref.split(), hyp.split()
    return {"cer": round(levenshtein(ref, hyp) / max(len(ref), 1), 4),
            "wer": round(levenshtein(ref_words, hyp_words) / max(len(ref_words), 1), 4),
            "ref_chars": len(ref), "ref_words": len(ref_words)}


def _cells(line: str) -> list[str]:
    line = line.replace("**", "").strip()
    parts = [p for p in re.split(r"\s*\|\s*|\t|\s{2,}", line) if p.strip()]
    return [" ".join(p.split()) for p in parts]


def table_row_match(rows, hypothesis: str) -> float:
    """Share of the reference rows found with exactly their cells, in order, on one output line."""
    found = {tuple(_cells(line)) for line in (hypothesis or "").splitlines() if line.strip()}
    return round(sum(tuple(row) in found for row in rows) / max(len(rows), 1), 4)


# --------------------------------------------------------------------------- #
# The pages
# --------------------------------------------------------------------------- #

def _font(size: int = FONT_SIZE):
    from PIL import ImageFont
    for path in FONT_FILES:
        if Path(path).is_file():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default(size)


def _page(lines, colour=0, background=255):
    from PIL import Image, ImageDraw
    image = Image.new("L", PAGE_SIZE, background)
    draw = ImageDraw.Draw(image)
    font, y = _font(), MARGIN
    for line in lines:
        draw.text((MARGIN, y), line, fill=colour, font=font)
        y += int(FONT_SIZE * 1.7)
    return image


def _table_page():
    from PIL import Image, ImageDraw
    image = Image.new("L", PAGE_SIZE, 255)
    draw = ImageDraw.Draw(image)
    font = _font()
    xs, row_h, top = (MARGIN, MARGIN + 470, MARGIN + 740, PAGE_SIZE[0] - MARGIN), 64, MARGIN
    for r, row in enumerate(TABLE):
        y = top + r * row_h
        for c, cell in enumerate(row):
            draw.text((xs[c] + 14, y + 14), cell, fill=0, font=font)
        draw.line((xs[0], y, xs[-1], y), fill=0, width=2)
    bottom = top + len(TABLE) * row_h
    draw.line((xs[0], bottom, xs[-1], bottom), fill=0, width=2)
    for x in xs:
        draw.line((x, top, x, bottom), fill=0, width=2)
    return image


def _two_columns_page():
    from PIL import Image, ImageDraw
    image = Image.new("L", PAGE_SIZE, 255)
    draw = ImageDraw.Draw(image)
    font = _font()
    for column, x in ((LEFT_COLUMN, MARGIN), (RIGHT_COLUMN, PAGE_SIZE[0] // 2 + 30)):
        for i, line in enumerate(column):
            draw.text((x, MARGIN + i * int(FONT_SIZE * 1.7)), line, fill=0, font=font)
    return image


def build_pages() -> list[dict]:
    """[{name, image, reference, kind}] (kind: text, table, blank)."""
    from PIL import ImageFilter
    return [
        {"name": "accents", "image": _page(ACCENTS), "reference": "\n".join(ACCENTS), "kind": "text"},
        {"name": "table", "image": _table_page(), "reference": "\n".join(" | ".join(r) for r in TABLE), "kind": "table"},
        {"name": "two_columns", "image": _two_columns_page(),
         "reference": "\n".join(LEFT_COLUMN + RIGHT_COLUMN), "kind": "text"},
        {"name": "symbols", "image": _page(SYMBOLS), "reference": "\n".join(SYMBOLS), "kind": "text"},
        {"name": "rotated_5deg", "image": _page(ROTATED).rotate(5, expand=False, fillcolor=255),
         "reference": "\n".join(ROTATED), "kind": "text"},
        {"name": "blurred", "image": _page(BLURRED).filter(ImageFilter.GaussianBlur(2.2)),
         "reference": "\n".join(BLURRED), "kind": "text"},
        {"name": "low_contrast", "image": _page(FAINT, colour=175, background=235),
         "reference": "\n".join(FAINT), "kind": "text"},
        {"name": "blank", "image": _page(()), "reference": "", "kind": "blank"},
    ]


# --------------------------------------------------------------------------- #
# The run, through the engine's own tool
# --------------------------------------------------------------------------- #

def _context(workspace: Path, vision):
    async def status(_text):
        return None

    settings = SimpleNamespace(agent=SimpleNamespace(max_tool_output_chars=20_000, python_executable=sys.executable,
                                                     command_timeout_s=600))
    return SimpleNamespace(services=SimpleNamespace(settings=settings, vision=vision), workspace=workspace,
                           status=status)


def score_page(page: dict, text: str) -> dict:
    from engine.tools.files.ocr import UNREADABLE_MARK
    marked = text.strip() == UNREADABLE_MARK
    row = {"page": page["name"], "kind": page["kind"], "marked_unreadable": marked}
    if page["kind"] == "blank":
        row["ok"] = marked
        return row
    row.update(error_rates(page["reference"], "" if marked else text))
    if page["kind"] == "table":
        row["table_rows"] = table_row_match(TABLE, text)
    return row


async def run(model: str, ollama_url: str, keep_alive: str, owner_framing: bool, pages: list[dict], folder: Path,
              guard) -> list[dict]:
    import httpx

    from engine.assistant.vision_service import VisionService
    from engine.llm.backends.ollama_client import OllamaClient
    from engine.llm.catalogue.model_registry import ModelRegistry
    from engine.tools.files.ocr import OcrDocumentTool

    client = OllamaClient(ollama_url, timeout_s=600, keep_alive=keep_alive)
    registry = ModelRegistry(client, folder / "models")
    vision = VisionService(client, registry, None, model, owner_framing=owner_framing)
    if await vision.model_name() != model:
        raise SystemExit(f"{model} is not an installed Ollama model with vision")
    loop = asyncio.get_running_loop()

    async def read(page: dict) -> dict:
        image = folder / f"{page['name']}.png"
        page["image"].save(image)
        workspace = folder / f"ws_{page['name']}"
        shutil.rmtree(workspace, ignore_errors=True)               # a page read again starts from an empty folder
        started = time.perf_counter()
        result = await OcrDocumentTool().run({"path": str(image), "mode": "accurate"}, _context(workspace, vision))
        seconds = round(time.perf_counter() - started, 2)
        if not result.ok:
            return {"page": page["name"], "error": result.output[:300], "seconds": seconds}
        text = next((workspace / "outputs").glob("*_ocr.txt")).read_text(encoding="utf-8")
        return {**score_page(page, text), "seconds": seconds, "text": text}

    rows = []
    for page in pages:
        # the guard blocks while it waits for a live chat to end: it runs in a thread, the page's read on this loop
        row = await asyncio.to_thread(
            guard.measure, lambda page=page: asyncio.run_coroutine_threadsafe(read(page), loop).result(),
            (httpx.HTTPError, OSError))
        rows.append(row)
        print(f"{page['name']:>13}: {json.dumps({k: v for k, v in row.items() if k != 'text'})}", flush=True)
    return rows


def summary(rows: list[dict]) -> dict:
    texts = [r for r in rows if "cer" in r]
    chars = sum(r["ref_chars"] for r in texts) or 1
    words = sum(r["ref_words"] for r in texts) or 1
    return {
        "pages": len(rows),
        "errors": sum("error" in r for r in rows),
        "cer_weighted": round(sum(r["cer"] * r["ref_chars"] for r in texts) / chars, 4),
        "wer_weighted": round(sum(r["wer"] * r["ref_words"] for r in texts) / words, 4),
        "table_rows": next((r["table_rows"] for r in rows if "table_rows" in r), None),
        "blank_marked": all(r.get("ok") for r in rows if r.get("kind") == "blank"),
        "false_unreadable": [r["page"] for r in texts if r["marked_unreadable"]],
        "seconds_total": round(sum(r.get("seconds", 0) for r in rows), 1),
    }


def _unload(ollama_url: str, model: str) -> None:
    import urllib.request
    body = json.dumps({"model": model, "keep_alive": 0}).encode()
    request = urllib.request.Request(ollama_url.rstrip("/") + "/api/generate", data=body,
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=60):
        pass


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[1], formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--model", default="qwen3.5:4b")
    parser.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    parser.add_argument("--keep-alive", default="10m")
    parser.add_argument("--no-owner-framing", action="store_true", help="ollama.vision_owner_framing off")
    parser.add_argument("--unload", action="store_true", help="unload the model from Ollama afterwards")
    parser.add_argument("--json", type=Path, help="write the rows and the summary here")
    parser.add_argument("--render-only", type=Path, help="only save the page images and their reference texts here")
    args = parser.parse_args()
    pages = build_pages()
    if args.render_only:
        args.render_only.mkdir(parents=True, exist_ok=True)
        for page in pages:
            page["image"].save(args.render_only / f"{page['name']}.png")
            (args.render_only / f"{page['name']}.txt").write_text(page["reference"], encoding="utf-8")
        return 0
    guard = bench_guard("")                 # the model runs in Ollama, which the live CarlEgid shares: nothing to stop
    with tempfile.TemporaryDirectory(prefix="carlegid-ocr-bench-") as tmp:
        try:
            rows = asyncio.run(run(args.model, args.ollama_url, args.keep_alive, not args.no_owner_framing, pages,
                                   Path(tmp), guard))
        finally:
            guard.close()
            if args.unload:
                _unload(args.ollama_url, args.model)
    result = {"model": args.model, "owner_framing": not args.no_owner_framing, "summary": summary(rows),
              "live": guard.summary(), "rows": rows}
    print(json.dumps(result["summary"], indent=1))
    if args.json:
        args.json.write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
