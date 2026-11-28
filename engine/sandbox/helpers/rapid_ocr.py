"""
Helper run in the agent's environment: fast OCR with RapidOCR (ONNX models).

For each given image it prints a JSON line {"image": ..., "text": ...}
rebuilding the lines in reading order (top to bottom, left to right).

Usage:  python rapid_ocr.py image1.png [image2.png ...]
"""

import json
import sys

LINE_TOLERANCE_PX = 12


def read_image(engine, path: str) -> str:
    result, _ = engine(path)
    if not result:
        return ""
    boxes = sorted(((min(p[1] for p in box), min(p[0] for p in box), text) for box, text, _score in result))
    lines, current, current_top = [], [], None
    for top, left, text in boxes:
        if current_top is None or abs(top - current_top) <= LINE_TOLERANCE_PX:
            current.append((left, text))
            current_top = top if current_top is None else current_top
        else:
            lines.append(" ".join(t for _, t in sorted(current)))
            current, current_top = [(left, text)], top
    if current:
        lines.append(" ".join(t for _, t in sorted(current)))
    return "\n".join(lines)


def main() -> None:
    from rapidocr_onnxruntime import RapidOCR

    engine = RapidOCR()
    for path in sys.argv[1:]:
        print(json.dumps({"image": path, "text": read_image(engine, path)}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
