"""
The Linux technician's offline kit (DI26): prepare, export and import what a diagnosis needs without the Internet.
Nothing is ever downloaded or installed by this command.

    python scripts/install/technician_kit.py plan --profile diagnosis [--profile video] --out FOLDER
        on the TARGET (offline is fine): the manifest for this machine (distribution, release, architecture,
        packages reused / to fetch with versions, SHA256, sizes, licences, sources) in FOLDER/manifest.json, the
        size before anything is fetched, and the commands to run on a CONNECTED machine of the same release
    python scripts/install/technician_kit.py verify FOLDER
        on the target: refuses an incompatible, incomplete, altered or unverifiable kit (nothing changes)
    python scripts/install/technician_kit.py import FOLDER [--kits DIR]
        verify, then an atomic import into <data_dir>/technician/kits (the last valid kit stays usable)
    python scripts/install/technician_kit.py install-command [--kits DIR]
        the command the OWNER runs to install from the current kit (root: CarlEgid never runs it)

Refreshing a kit: run plan again after `sudo apt update` on the target (the index the hashes come from), fetch the new
list, import it: the previous kit is replaced only when the new one is complete and verified. Whole archives are
never downloaded or redistributed by default. Profiles: diagnosis, video, audio, network, bluetooth,
firmware, disk, apt-recovery (the profiles of each case: technician/routing.py KIT_PROFILES).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def _host() -> dict:
    from engine.domains.computing.sysadmin.technician import host

    return host.profile().to_dict()


def _kits(value: str) -> Path:
    if value:
        return Path(value).expanduser()
    from engine.core.settings import get_settings

    return Path(get_settings().paths.data_dir) / "technician" / "kits"


def _size(number: int) -> str:
    return f"{number / 1024 ** 2:.1f} MB"


def cmd_plan(args) -> int:
    from engine.domains.computing.sysadmin.technician import kit

    manifest = kit.plan(args.profile or ["diagnosis"], _host())
    out = Path(args.out).expanduser()
    (out / "debs").mkdir(parents=True, exist_ok=True)
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    rows = manifest["packages"]
    print(f"kit {manifest['kit_id']} for {manifest['distro']} {manifest['release']} {manifest['arch']} "
          f"({manifest['coverage']})")
    print(f"  reused (installed): {sum(r['state'] == 'installed' for r in rows)}, "
          f"{_size(manifest.get('size_reused', 0))}")
    print(f"  to fetch: {sum(r['state'] == 'to_fetch' for r in rows)}, {_size(manifest.get('size_to_fetch', 0))}")
    for problem in manifest.get("problems", []):
        print(f"  problem: {problem}")
    for line in manifest.get("fetch_commands", []):
        print(f"  {line}")
    print(f"manifest: {out / 'manifest.json'}")
    return 0


def cmd_verify(args) -> int:
    from engine.domains.computing.sysadmin.technician import kit_verify

    report = kit_verify.verify(Path(args.folder).expanduser(), _host())
    for line in report["checked"]:
        print(f"  ok: {line}")
    for line in report["refused"]:
        print(f"  REFUSED: {line}")
    print("kit verified" if report["ok"] else "kit refused: nothing was changed")
    return 0 if report["ok"] else 1


def cmd_import(args) -> int:
    from engine.domains.computing.sysadmin.technician import kit_verify

    report = kit_verify.import_kit(Path(args.folder).expanduser(), _kits(args.kits), _host())
    for line in report["refused"]:
        print(f"  REFUSED: {line}")
    print(f"imported into {report['imported']}" if report["imported"] else "not imported: nothing was changed")
    return 0 if report["imported"] else 1


def cmd_install_command(args) -> int:
    from engine.domains.computing.sysadmin.technician import kit_verify

    folder = kit_verify.current_kit(_kits(args.kits))
    if folder is None:
        print("no imported kit")
        return 1
    action = kit_verify.install_action(folder)
    print(f"run in a terminal (administrator rights: CarlEgid never runs it):\n  {action['command']}\n"
          f"undo: {action['undo']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    plan = sub.add_parser("plan", help="the manifest of this target (nothing fetched)")
    plan.add_argument("--profile", action="append", help="diagnosis, video, audio, network, bluetooth, firmware, disk, apt-recovery")
    plan.add_argument("--out", required=True)
    plan.set_defaults(run=cmd_plan)
    for name, run in (("verify", cmd_verify), ("import", cmd_import)):
        command = sub.add_parser(name)
        command.add_argument("folder")
        if name == "import":
            command.add_argument("--kits", default="")
        command.set_defaults(run=run)
    install = sub.add_parser("install-command", help="the owner's command to install from the current kit")
    install.add_argument("--kits", default="")
    install.set_defaults(run=cmd_install_command)
    args = parser.parse_args(argv)
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
