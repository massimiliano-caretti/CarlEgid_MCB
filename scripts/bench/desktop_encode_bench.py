"""
How take_screenshot's picture should be encoded once the desktop helper (carlegid-deskd, docs/DESKD.md) grabs the
screen in about a millisecond (DESK-06): the encoder, not the grab, is then the cost (DESK-00 deskd arm: PNG 39.6 ms
of a 36.8 ms p50 observation). Each candidate is measured for time, size and legibility, on two pictures:

  screen   the private Xvfb's own screen (1920x1080, the DESK-00 GTK 4 fixture app) grabbed by the helper: the time
           and size of a real frame, from the helper's BGRX ring to the encoded bytes (conversion included)
  text     a 1920x1080 page of UI text drawn here with the system's fonts (DejaVu Sans 10 / 11 / 13 px, DejaVu Sans
           Mono 12 px; dark, grey, light-grey, red and blue on white, white on dark and on blue), whose words are known: legibility = the share of those words
           tesseract reads back from the DECODED picture (the lossless original is the ceiling)

    python scripts/bench/desktop_encode_bench.py [--repeats 15] [--out eval/results/desk-00/<date>_xvfb_encode.jsonl]

Nothing of the owner's screen is read: the screen is a private Xvfb (desktop_bench_display.py). Without tesseract
the legibility column is empty; without the helper (cargo) the screen picture is skipped.
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import os
import random
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

RESULTS = ROOT / "eval" / "results" / "desk-00"
FONTS = {"sans": "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
         "mono": "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"}
WORDS = ("file edit view search terminal help settings window open save close project branch commit merge "
         "status error warning message folder document image report invoice total amount address number "
         "account balance transfer payment date time monday tuesday january february network printer screen "
         "button cancel apply delete rename refresh download upload server client python value result").split()


def _rgb(view, width: int, height: int, stride: int):
    from PIL import Image

    return Image.frombuffer("RGB", (width, height), view, "raw", "BGRX", stride, 1)


def _today_png(view, width: int, height: int, stride: int) -> tuple[bytes, str]:
    """take_screenshot's encoder today: BGRX -> RGB through numpy, then mss.tools.to_png (zlib level 6)."""
    import mss.tools
    import numpy

    pixels = numpy.frombuffer(view, dtype=numpy.uint8).reshape(height, stride // 4, 4)
    rgb = pixels[:, :width, 2::-1].tobytes()
    return mss.tools.to_png(rgb, (width, height)), "png"


def _pil(fmt: str, **options):
    def encode(view, width: int, height: int, stride: int) -> tuple[bytes, str]:
        image = _rgb(view, width, height, stride)
        out = io.BytesIO()
        image.save(out, fmt, **options)
        return out.getvalue(), fmt.lower()
    return encode


def _engine(fmt: str):
    def encode(view, width: int, height: int, stride: int) -> tuple[bytes, str]:
        from engine.tools.desktop import frame_encode

        return frame_encode.encode_bgrx(view, width, height, stride, fmt)
    return encode


CANDIDATES = {
    "today_png6_mss": _today_png,
    "png_level1": _pil("PNG", compress_level=1),
    "png_level0": _pil("PNG", compress_level=0),
    "jpeg_q90_444": _pil("JPEG", quality=90, subsampling=0),
    "jpeg_q85_420": _pil("JPEG", quality=85, subsampling=2),
    "jpeg_q75_420": _pil("JPEG", quality=75, subsampling=2),
    "webp_lossless_m0": _pil("WEBP", lossless=True, method=0),
    "webp_q85_m0": _pil("WEBP", quality=85, method=0),
    "engine_png_fast": _engine("png_fast"),
    "engine_jpeg": _engine("jpeg"),
}


# --------------------------------------------------------------------------- pictures

def text_page(width: int = 1920, height: int = 1080, seed: int = 6) -> tuple[bytes, list[str]]:
    """A BGRX page of UI-like text with known words (grey on white, white on dark), and those words."""
    from PIL import Image, ImageDraw, ImageFont

    rng = random.Random(seed)
    image = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    draw.rectangle([0, 0, width, 40], fill=(48, 48, 52))
    draw.rectangle([0, 40, 260, height], fill=(242, 242, 242))
    words: list[str] = []
    draw.rectangle([1120, 820, width, height], fill=(43, 87, 151))
    blocks = [((12, 10, width - 12, 34), "sans", 13, (240, 240, 240)),       # a dark title bar
              ((16, 56, 250, height - 10), "sans", 13, (60, 60, 60)),         # a side bar
              ((280, 56, 1100, 560), "sans", 11, (30, 30, 30)),               # small body text
              ((280, 580, 1100, height - 10), "mono", 12, (20, 20, 20)),      # a terminal / code
              ((1120, 56, width - 16, 420), "sans", 13, (90, 90, 90)),        # grey secondary text
              ((1120, 430, width - 16, 600), "sans", 10, (136, 136, 136)),    # tiny light-grey hints
              ((1120, 610, width - 16, 700), "sans", 11, (204, 0, 0)),        # red error text
              ((1120, 710, width - 16, 810), "sans", 11, (0, 102, 204)),      # blue links
              ((1130, 830, width - 16, height - 10), "sans", 10, (255, 255, 255))]  # white on a coloured bar
    for (left, top, right, bottom), family, size, colour in blocks:
        font = ImageFont.truetype(FONTS[family], size)
        line_height = size + 6
        y = top
        while y + line_height <= bottom:
            line, x = [], left
            while True:
                word = rng.choice(WORDS)
                advance = draw.textlength(word + " ", font=font)
                if x + advance > right:
                    break
                line.append(word)
                x += advance
            draw.text((left, y), " ".join(line), font=font, fill=colour)
            words += line
            y += line_height
    raw = image.tobytes("raw", "BGRX")
    return raw, words


def ocr_words(data: bytes) -> list[str] | None:
    """The words tesseract reads in an encoded picture (None without tesseract)."""
    if not shutil.which("tesseract"):
        return None
    from PIL import Image

    with tempfile.TemporaryDirectory(prefix="carlegid_encode_ocr_") as folder:
        path = Path(folder) / "page.png"
        Image.open(io.BytesIO(data)).convert("RGB").save(path, "PNG", compress_level=1)   # decoded, then lossless
        done = subprocess.run(["tesseract", str(path), "-", "--psm", "3", "-l", "eng"], capture_output=True,
                              text=True, timeout=300)
    return [word.strip(".,;:!?'\"()[]").lower() for word in done.stdout.split() if word.strip()]


def psnr(original: bytes, width: int, height: int, stride: int, data: bytes) -> float:
    """Peak signal-to-noise ratio (dB) of the decoded picture against the BGRX original (inf = identical)."""
    import math

    import numpy
    from PIL import Image

    source = numpy.frombuffer(original, dtype=numpy.uint8).reshape(height, stride // 4, 4)[:, :width, 2::-1]
    decoded = numpy.asarray(Image.open(io.BytesIO(data)).convert("RGB"))
    error = numpy.mean((source.astype(numpy.float64) - decoded.astype(numpy.float64)) ** 2)
    return float("inf") if error == 0 else round(10 * math.log10(255 ** 2 / error), 2)


def word_recall(truth: list[str], read: list[str]) -> float:
    """The share of the true words read back (multiset intersection)."""
    from collections import Counter

    got = Counter(read)
    hit = 0
    for word, count in Counter(truth).items():
        hit += min(count, got.get(word, 0))
    return round(hit / len(truth), 4) if truth else 0.0


async def screen_frame() -> tuple[bytes, int, int, int] | None:
    """The private Xvfb's screen with the fixture app, grabbed by the helper: (BGRX bytes, width, height, stride)."""
    from desktop_bench_display import missing
    from desktop_deskd_rig import Desk, build

    helper, _rig, why = build()
    if why or missing():
        return None
    async with Desk(helper) as desk:
        await asyncio.sleep(0.5)
        frame = await desk.client.capture(force=True)
        data = bytes(desk.client.frame_view(frame))
        await desk.client.frame_done(frame)
        return data, frame.width, frame.height, frame.stride


def measure(view: bytes, width: int, height: int, stride: int, repeats: int) -> dict:
    out = {}
    for name, encode in CANDIDATES.items():
        times, data = [], b""
        for _ in range(repeats):
            started = time.perf_counter_ns()
            data, _suffix = encode(memoryview(view), width, height, stride)
            times.append((time.perf_counter_ns() - started) / 1e6)
        quality = psnr(view, width, height, stride, data)
        out[name] = {"ms_p50": round(statistics.median(times), 2), "ms_min": round(min(times), 2),
                     "bytes": len(data), "psnr_db": None if quality == float("inf") else quality, "_data": data}
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--repeats", type=int, default=15)
    parser.add_argument("--out", type=Path)
    options = parser.parse_args(argv)
    records = []
    frame = asyncio.run(screen_frame())
    if frame is not None:
        results = measure(*frame, options.repeats)
        for name, row in results.items():
            row.pop("_data")
            records.append({"type": "encode", "picture": "screen", "candidate": name, **row})
    page, truth = text_page()
    results = measure(page, 1920, 1080, 1920 * 4, options.repeats)
    for name, row in results.items():
        read = ocr_words(row.pop("_data"))
        records.append({"type": "encode", "picture": "text", "candidate": name, **row,
                        "words": len(truth), "word_recall": None if read is None else word_recall(truth, read)})
    commit = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"], capture_output=True,
                            text=True).stdout.strip()
    header = {"type": "run", "bench": "desk-00-encode", "date": datetime.now().isoformat(timespec="seconds"),
              "commit": commit, "repeats": options.repeats, "screen": "private Xvfb 1920x1080, GTK 4 fixture app",
              "machine": {"cpus": os.cpu_count(), "load": [round(v, 2) for v in os.getloadavg()]},
              "tesseract": shutil.which("tesseract") or ""}
    out = options.out or RESULTS / f"{datetime.now():%Y-%m-%d_%H%M%S}_xvfb_encode.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8") as handle:
        for record in [header] + records:
            handle.write(json.dumps(record) + "\n")
    for record in records:
        print(f"{record['picture']:6} {record['candidate']:18} {record['ms_p50']:7.2f} ms {record['bytes']:>9} B"
              f"  psnr {record['psnr_db'] or 'lossless'}"
              + (f"  recall {record['word_recall']} of {record['words']} words" if record.get("word_recall") is not None
                 else ""))
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
