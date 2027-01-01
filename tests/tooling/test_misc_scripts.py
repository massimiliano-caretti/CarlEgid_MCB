"""
D11 (a): start / open / install scripts have macOS fallbacks (`ipconfig getifaddr` and `open` instead of
`hostname -I` and `xdg-open`, chosen with `uname -s`); every script still passes `bash -n`.
The scripts are never run whole here (they would start CarlEgid): the address helper is extracted and run with fake
`uname` / `ipconfig` / `hostname` commands.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
LINUX = ROOT / "LINUX"
SHELL = sorted(path.relative_to(ROOT).as_posix() for folder in ("scripts", "LINUX", "MAC_OS")
               for kind in ("*.sh", "*.command") for path in (ROOT / folder).rglob(kind))
BASH = shutil.which("bash")


@pytest.mark.skipif(BASH is None, reason="bash not installed")
@pytest.mark.parametrize("name", SHELL)
def test_every_script_parses(name):
    assert subprocess.run([BASH, "-n", str(ROOT / name)], capture_output=True).returncode == 0


@pytest.mark.skipif(BASH is None, reason="bash not installed")
@pytest.mark.parametrize("name", ("start", "stop", "open"))
def test_the_old_launcher_places_pass_the_call_on(name, tmp_path):
    """Icons, login items and command lines made before 0828 point at scripts/launch: they keep working, with every
    argument, from any folder and through a path with spaces."""
    root = tmp_path / "engine folder"
    (root / "scripts" / "launch").mkdir(parents=True)
    (root / "LINUX").mkdir()
    old = root / "scripts" / "launch" / f"{name}_carlegid.sh"
    shutil.copy(ROOT / "scripts" / "launch" / old.name, old)
    assert os.access(old, os.X_OK) and (LINUX / old.name).is_file()
    new = root / "LINUX" / old.name
    new.write_text('#!/bin/sh\nprintf "%s|" "$@"\nexit 7\n')
    new.chmod(0o755)
    done = subprocess.run([str(old), "--no-browser", "two words"], capture_output=True, text=True, cwd="/")
    assert done.stdout == "--no-browser|two words|" and done.returncode == 7


def test_the_old_windows_launcher_points_at_the_new_one():
    old = ROOT / "scripts" / "launch" / "windows" / "carlegid.ps1"
    target = re.search(r'Join-Path \$PSScriptRoot "([^"]+)"', old.read_text(encoding="utf-8")).group(1)
    assert (old.parent / target.replace("\\", "/")).resolve() == ROOT / "WINDOWS" / "support" / "carlegid.ps1"


def test_linux_only_commands_have_a_macos_branch():
    start = (LINUX / "start_carlegid.sh").read_text()
    assert 'uname -s' in start and "ipconfig getifaddr" in start and 'open "$URL"' in start
    assert "hostname -I" in start and 'xdg-open "$URL"' in start                    # Linux unchanged
    opener = (LINUX / "open_carlegid.sh").read_text()
    darwin = opener.index('"Darwin"')
    assert darwin < opener.index('exec xdg-open') and 'exec open "$URL"' in opener
    desktop = (LINUX / "support" / "install_desktop.sh").read_text()
    assert '"Darwin"' in desktop and "LaunchAgents" in desktop and desktop.index('"Darwin"') < desktop.index("[Desktop Entry]")


def _addresses(tmp_path: Path, system: str) -> list[str]:
    text = (LINUX / "start_carlegid.sh").read_text()
    function = re.search(r"^local_addresses\(\) \{\n.*?^\}\n", text, re.MULTILINE | re.DOTALL).group(0)
    fake = tmp_path / system
    fake.mkdir()
    scripts = {"uname": f'echo {system}',
               "ipconfig": '[ "$2" = en0 ] && echo 192.168.1.7 || exit 1',
               "hostname": '[ "$1" = -I ] && echo "10.0.0.5 172.17.0.1" || exit 1'}
    for name, body in scripts.items():
        (fake / name).write_text(f"#!/bin/sh\n{body}\n")
        (fake / name).chmod(0o755)
    env = {**os.environ, "PATH": f"{fake}:{os.environ.get('PATH', '')}"}
    done = subprocess.run([BASH, "-c", function + "local_addresses"], capture_output=True, text=True, env=env)
    return done.stdout.split()


@pytest.mark.skipif(BASH is None, reason="bash not installed")
def test_local_addresses_on_linux_and_macos(tmp_path):
    assert _addresses(tmp_path, "Linux") == ["10.0.0.5", "172.17.0.1"]
    assert _addresses(tmp_path, "Darwin") == ["192.168.1.7"]
