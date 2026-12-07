"""
Builds CarlEgid's own 3D head once, from his views, for the 3D button of his animated face (owner 2026-11-16;
engine/integrations/avatar_faces.py). Run it when his photographs are ready:

    ~/miniforge3/envs/chatbot_llm/bin/python scripts/dev/build_carlegid_head.py [--views DIR] [--min-views 3]

  - the views: the files of his folder named (1_frontale, 2_tre_quarti_sinistra, 3_tre_quarti_destra,
    4_profilo_sinistro, 5_profilo_destro, 6_dal_basso_mento_alzato, 7_da_dietro, 8_dall_alto; .png / .jpg), the ones
    that exist; fewer than --min-views: nothing is built (one frontal photo works in the avatar app, but its depth is a
    template, so the photograph alone is kept by default)
  - built by `<command> call create_avatar_3d` in its own process, its 3D state in a temporary folder: the running
    instance and the saved head it restores (<storage>/current.npz) are never touched; body "male"
  - written to <storage>/carlegid_head.npz (integrations.avatar_photo.storage_dir, "" = CarlEgid's media folder avatar/heads)
    or --out; an existing file is kept beside it as carlegid_head.<time>.npz, never deleted
  - the engine loads it read-only the next time his face is shown (no restart needed)
CPU heavy (minutes): run it while nobody is using CarlEgid.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

VIEWS = ("1_frontale", "2_tre_quarti_sinistra", "3_tre_quarti_destra", "4_profilo_sinistro", "5_profilo_destro",
         "6_dal_basso_mento_alzato", "7_da_dietro", "8_dall_alto")
SUFFIXES = (".png", ".jpg", ".jpeg", ".webp")
TIMEOUT_S = 3600


# --------------------------------------------------------------------------- #
# His views and where the head goes
# --------------------------------------------------------------------------- #

def views_in(folder: Path) -> list[Path]:
    """His views that exist, in the order of the names above."""
    found = []
    for name in VIEWS:
        path = next((folder / f"{name}{suffix}" for suffix in SUFFIXES if (folder / f"{name}{suffix}").is_file()), None)
        if path is not None:
            found.append(path)
    return found


def defaults() -> tuple[str, Path]:
    """The avatar app's command and the head's file from CarlEgid's settings."""
    from engine.core.settings.loading import get_settings
    from engine.integrations import avatar_faces, avatar_instance, avatar_photo

    settings = get_settings()
    found = avatar_photo.options(settings)
    explicit = str(found.get("carlegid_head_3d") or "").strip()
    if explicit:
        return str(found["command"]), Path(explicit).expanduser()
    from engine.storage import media_home

    media_home.configure(settings.paths.data_dir)         # his head goes to CarlEgid's own media folder
    where = avatar_instance.folders(found, settings.paths.data_dir, avatar_faces.CarlEgid)
    return str(found["command"]), where["storage"] / avatar_faces.HEAD_FILE


def keep_old(target: Path) -> None:
    if target.exists():
        kept = target.with_name(f"{target.stem}.{time.strftime('%Y%m%d-%H%M%S')}{target.suffix}")
        target.rename(kept)
        print(f"the previous head is kept as {kept}")


# --------------------------------------------------------------------------- #
# The build
# --------------------------------------------------------------------------- #

def build(command: str, photos: list[Path], target: Path) -> int:
    words = shlex.split(command)
    program = shutil.which(words[0]) if words else None
    if program is None:
        print(f"{command} is not installed: nothing built", file=sys.stderr)
        return 1
    arguments = json.dumps({"photos": [str(path) for path in photos], "body": "male"})
    with tempfile.TemporaryDirectory(prefix="carlegid_head_") as scratch:
        from engine.integrations import avatar_instance

        environment = {**os.environ, avatar_instance.STORAGE_ENV: scratch}
        environment.pop(avatar_instance.CONFIG_ENV, None)
        started = time.monotonic()
        done = subprocess.run([program, *words[1:], "call", "create_avatar_3d", arguments], cwd=scratch,
                              env=environment, capture_output=True, text=True, timeout=TIMEOUT_S)
        built = Path(scratch) / "current.npz"
        if done.returncode != 0 or not built.is_file():
            print(done.stderr[-2000:] or done.stdout[-2000:], file=sys.stderr)
            return 1
        target.parent.mkdir(parents=True, exist_ok=True)
        keep_old(target)
        shutil.copy2(built, target)
    print(f"CarlEgid's 3D head from {len(photos)} views in {time.monotonic() - started:.0f} s: {target}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Build CarlEgid's own 3D head from his views (once)")
    parser.add_argument("--views", type=Path, default=Path("~/facce di CarlEgid"), help="the folder of his views")
    parser.add_argument("--min-views", type=int, default=3, help="fewer views than this: nothing is built")
    parser.add_argument("--out", type=Path, help="the head's file (default: from the settings)")
    args = parser.parse_args()
    command, target = defaults()
    photos = views_in(args.views.expanduser())
    if len(photos) < max(1, args.min_views):
        print(f"{len(photos)} of his views in {args.views}: at least {args.min_views} needed, nothing built")
        return 1
    return build(command, photos, (args.out or target).expanduser())


if __name__ == "__main__":
    sys.exit(main())
