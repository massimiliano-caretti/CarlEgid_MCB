"""
Writes engine/assistant/artifacts/kinds/font_metrics_table.py: the advance widths (per mille of an em) of the
printable ASCII letters of the faces engine/assistant/artifacts/kinds/font_metrics.py measures with, read with Pillow
from the fonts installed here (a developer's tool: the engine never reads a font file).

    python scripts/dev/font_metrics.py           writes the table
    python scripts/dev/font_metrics.py --check   exit code 1 when the table is not what the fonts give

The faces stand in, a little wide, for the fonts a .pptx names (slides_pptx_build.py): Liberation Sans (Arial's
metrics) for Calibri, Noto Serif for Georgia; a measure made with them errs toward smaller type, never a cut line.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TARGET = ROOT / "engine/assistant/artifacts/kinds/font_metrics_table.py"
FACES = {"sans": "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
         "sans_bold": "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
         "serif": "/usr/share/fonts/truetype/noto/NotoSerif-Regular.ttf",
         "serif_bold": "/usr/share/fonts/truetype/noto/NotoSerif-Bold.ttf"}


def table() -> str:
    from PIL import ImageFont

    lines = ['"""The advance widths of the letters " " to "~" (ASCII 32-126), per mille of an em, of the faces',
             "font_metrics.py measures with, written by scripts/dev/font_metrics.py from",
             ", ".join(Path(path).stem for path in FACES.values()) + '."""', ""]
    for name, path in FACES.items():
        font = ImageFont.truetype(path, 1000)
        widths = [str(round(font.getlength(chr(code)))) for code in range(32, 127)]
        chunks = [" ".join(widths[i:i + 24]) + (" " if i + 24 < len(widths) else "") for i in range(0, len(widths), 24)]
        lines.append(f"{name.upper()} = (" + "\n".ljust(len(name) + 5).join(f'"{chunk}"' for chunk in chunks) + ")")
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    text = table()
    if args.check:
        same = TARGET.read_text(encoding="utf-8") == text
        print("font_metrics_table.py " + ("is current" if same else "differs from the fonts"))
        return 0 if same else 1
    TARGET.write_text(text, encoding="utf-8")
    print(f"written {TARGET.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
