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

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
BASH = shutil.which("bash")


@pytest.mark.skipif(BASH is None, reason="bash not installed")
@pytest.mark.parametrize("name", sorted(p.relative_to(SCRIPTS).as_posix() for p in SCRIPTS.rglob("*.sh")))
def test_every_script_parses(name):
    assert subprocess.run([BASH, "-n", str(SCRIPTS / name)], capture_output=True).returncode == 0


def test_linux_only_commands_have_a_macos_branch():
    start = (SCRIPTS / "launch" / "start_carlegid.sh").read_text()
    assert 'uname -s' in start and "ipconfig getifaddr" in start and 'open "$URL"' in start
    assert "hostname -I" in start and 'xdg-open "$URL"' in start                    # Linux unchanged
    opener = (SCRIPTS / "launch" / "open_carlegid.sh").read_text()
    darwin = opener.index('"Darwin"')
    assert darwin < opener.index('exec xdg-open') and 'exec open "$URL"' in opener
    desktop = (SCRIPTS / "install" / "install_desktop.sh").read_text()
    assert '"Darwin"' in desktop and "LaunchAgents" in desktop and desktop.index('"Darwin"') < desktop.index("[Desktop Entry]")


def _addresses(tmp_path: Path, system: str) -> list[str]:
    text = (SCRIPTS / "launch" / "start_carlegid.sh").read_text()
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
