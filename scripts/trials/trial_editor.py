"""
Trial PC-2.4, the clients' half (scripts/trials/run_all.py): scripts/bench/editor_first_token.py on its fake engine,
twice: the JetBrains panel's render rule before PC-2.4 (--render debounce) and after (--render throttle); VS Code and
ACP are this checkout's (their "before" needs a checkout from before PC-2.4: not run here). No engine, no model.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import trial_common as common  # noqa: E402

BENCH = common.ROOT / "scripts" / "bench" / "editor_first_token.py"


def medians(report: dict) -> dict:
    """{client: median overhead of the later sends (ms)} or the client's error."""
    found = {}
    for client, value in (report.get("clients") or {}).items():
        later = ((value.get("summary") or {}).get("later_sends") or {}).get("overhead_ms") or {}
        found[client] = later.get("median") if "summary" in value else f"not measured: {value.get('error', '')[:80]}"
    return found


def main(argv: list[str] | None = None) -> int:
    parser = common.parser(__doc__.split("\n\n")[0], engine=False)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    common.finish_on_sigterm()
    numbers: dict = {}
    codes = []
    try:
        for render in ("debounce", "throttle"):
            path = args.out / f"pc24-editor-clients.{render}.bench.json"
            done = subprocess.run([sys.executable, str(BENCH), "--runs", "15", "--render", render, "--json", str(path)])
            codes.append(done.returncode)
            report = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
            numbers[f"overhead_median_ms_{render}"] = medians(report)
    finally:
        ok = codes == [0, 0] and all(isinstance(v, (int, float)) for found in numbers.values() for v in found.values())
        text = "; ".join(f"{key}: {value}" for key, value in numbers.items()) or "not measured"
        common.write_facts(args.facts, "passed" if ok else "failed", numbers, text)
    print(text, flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
