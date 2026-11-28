"""
The one registry of the persons' errors (engine/assistant/corrections/registry.py, TODO_LIST R28.7) read for the one
who fixes them, and its anonymous part written next to the corrections, exported with them:

    python scripts/dev/casebook.py                  # every kind: how often, where, in which language
    python scripts/dev/casebook.py --lines KIND     # the lines KIND caught on THIS machine (to write a general fix)
    python scripts/dev/casebook.py --write          # engine/assistant/corrections/casebook.json: kinds, counts and
                                                    # days only, checked by the export guard (private_text.py)

Every user of this CarlEgid is on this machine for now (the owner, 2026-11-10), so the registry holds them all.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

DEV = Path(__file__).resolve().parents[2]
CASEBOOK = DEV / "engine" / "assistant" / "corrections" / "casebook.json"


def main() -> int:
    sys.path.insert(0, str(DEV))
    from engine.assistant.corrections import registry

    registry.configure(DEV / "data")
    if "--lines" in sys.argv:
        kind = sys.argv[sys.argv.index("--lines") + 1]
        for line in registry.lines(kind):
            print("-", line)
        return 0
    if "--write" in sys.argv:
        from engine.assistant.corrections import catalog

        cases = registry.anonymous()
        for case in cases:                              # the rule behind each kind (the correction's own words)
            entry = catalog.by_name(case["kind"])
            if entry is not None:
                case.update(where=entry.where, how=entry.how, rule=entry.rule)
        CASEBOOK.write_text(json.dumps({"cases": cases}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"{len(cases)} kinds written to {CASEBOOK.relative_to(DEV)}")
        return 0
    from engine.assistant.corrections import catalog

    for row in registry.counts():
        entry = catalog.by_name(row["kind"])
        print(f"{row['count']:6d}  {row['source']:5s} {row['language'] or '--':3s} {row['kind']:22s} "
              f"{entry.rule[:70] if entry else '(no catalog entry)'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
