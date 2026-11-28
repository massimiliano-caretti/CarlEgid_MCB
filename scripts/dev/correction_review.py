"""
Writes the native reader's sheets of the corrections' other languages (TODO_LIST R28.5): docs/review/R28.5-<code>.md,
one per language of engine/assistant/corrections/languages (fr, es, de, pt, ru, zh, ja), generated from its words
module (corrections/languages/review.py). --check: exit 1 when a committed sheet is not current.

    python scripts/dev/correction_review.py [--check]
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from engine.assistant.corrections import languages  # noqa: E402
from engine.assistant.corrections.languages import review  # noqa: E402

if __name__ == "__main__":
    stale = []
    for code in languages.PENDING:
        sheet, fresh = review.path(ROOT, code), review.render(code)
        if "--check" in sys.argv:
            if not sheet.is_file() or sheet.read_text(encoding="utf-8") != fresh:
                stale.append(str(sheet.relative_to(ROOT)))
            continue
        sheet.parent.mkdir(parents=True, exist_ok=True)
        sheet.write_text(fresh, encoding="utf-8")
        print(f"{sheet.relative_to(ROOT)}: {fresh.count(chr(10))} lines")
    if stale:
        print("Not current (run python scripts/dev/correction_review.py): " + ", ".join(stale), file=sys.stderr)
        raise SystemExit(1)
