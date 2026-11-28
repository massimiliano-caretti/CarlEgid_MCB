"""
Helper run in the agent's Python environment: formula recognition (image -> LaTeX) with pix2tex (LaTeX-OCR, MIT),
offline. pix2tex keeps its model weights inside its package folder (pix2tex/model/checkpoints); they are downloaded
ONCE by the user (with network) — this helper runs in the sandbox with the network off and reports when they are
missing instead of trying to download them.

Request: {"image": path}. Answer (last stdout line): "CARLEGID_MATHOCR_RESULT {json}" = {"ok", "latex", "sympy",
"error", "missing", "weights_missing"}.
"""

from __future__ import annotations

import json
import os
import sys

MARKER = "CARLEGID_MATHOCR_RESULT "


def reply(payload: dict) -> None:
    print(MARKER + json.dumps(payload, ensure_ascii=False, default=str))


def main(raw: str) -> dict:
    request = json.loads(raw)
    image_path = str(request.get("image") or "")
    if not os.path.isfile(image_path):
        return {"ok": False, "error": f"{image_path} is not a file"}
    try:
        import pix2tex
        from PIL import Image
    except ModuleNotFoundError as exc:
        return {"ok": False, "missing": (exc.name or "pix2tex").split(".")[0], "error": str(exc)}
    checkpoints = os.path.join(os.path.dirname(pix2tex.__file__), "model", "checkpoints")
    if not os.path.isdir(checkpoints) or not any(name.endswith(".pth") for name in os.listdir(checkpoints)):
        return {"ok": False, "weights_missing": True,
                "error": "the pix2tex model weights are not downloaded yet (one-time download, ~100 MB, with the "
                         "user's permission: run 'latexocr' or 'pix2tex' once with the network on)"}
    from pix2tex.cli import LatexOCR

    model = LatexOCR()
    latex = model(Image.open(image_path).convert("RGB"))
    answer = {"ok": True, "latex": latex}
    try:
        from sympy.parsing.latex import parse_latex

        answer["sympy"] = str(parse_latex(latex))
    except Exception:                           # antlr4 missing or a formula the parser does not accept
        answer["sympy"] = None
    return answer


if __name__ == "__main__":
    try:
        reply(main(sys.argv[1] if len(sys.argv) > 1 else "{}"))
    except Exception as exc:                    # every failure becomes an answer, never a traceback only
        reply({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
