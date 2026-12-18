"""
Repository understanding learned from the user's own projects (LAB-4, docs/LAB.md): per project, the verified fixes
recorded and the recall@k of the localization ranking on the held-out (unseen) fixes, with n (none = unknown, never
zero): the files shown, today's ranking from the recorded signals, the ranking with the weights learned on the
development fixes, the symbols picked; and whether lab.learned_localization would use the learned weights there.

    python scripts/eval/repo_understanding.py [--user ID] [--data-dir DIR] [--json]

Read only: no model, no GPU, nothing refreshed or written. The fixed files are named by the project's own paths, so
the printout stays on this computer (it is the user's own data).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _line(name: str, recalls: dict | None) -> str:
    if not recalls:
        return f"    {name:<9} -"
    return f"    {name:<9} " + "  ".join(f"{k} {'-' if v is None else f'{v:.2f}'}" for k, v in recalls.items())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--user", default=None, help="the account id (default: guest)")
    parser.add_argument("--data-dir", default=None, help="the data folder (default: the settings' one)")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if args.data_dir is None:
        from engine.core.settings import get_settings

        args.data_dir = str(get_settings().paths.data_dir)
    from engine.coding.analysis.localization.learned import report

    projects = report(args.data_dir, args.user)
    if args.json:
        print(json.dumps(projects, ensure_ascii=False, indent=1))
        return 0
    if not projects:
        print("No verified fix recorded yet.")
        return 0
    for item in projects:
        project = item["project"]
        print(f"{project.get('root') or project.get('key')}  ({project.get('kind', '?')} {project.get('key')})")
        print(f"  fixes {item['fixes']}, verified {item['verified']}, development {item['development']}, "
              f"held out {item['held_out']['n']}")
        print(_line("shown", item["held_out"]["shown"]))
        print(_line("baseline", item["held_out"]["baseline"]))
        print(_line("learned", item["held_out"]["learned"]))
        print(_line("symbols", item["symbols"]["recall"]) + f"   (n {item['symbols']['n']})")
        print(f"  learned weights used: {'yes' if item['use'] else 'no'} ({item['why']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
