"""
Where the ComfyUI that CarlEgid talks to keeps its files on this computer: output/, input/ and temp/, as ComfyUI itself
computes them (folder_paths.py and main.py): --base-directory replaces the install folder; --output-directory and
--input-directory name the folder itself; --temp-directory names the folder that holds temp/. The command line comes from
the running server (GET /system_stats "argv"), else from comfyui.extra_args; relative paths are read from
comfyui.root_dir (the folder CarlEgid starts it in).

Only a ComfyUI on this computer (a loopback base_url) has folders here: None for one on another computer.
"""

from __future__ import annotations

import ipaddress
import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

LOCAL_NAMES = frozenset({"localhost", "localhost.localdomain"})


@dataclass(frozen=True)
class Folders:
    output: Path
    input: Path
    temp: Path

    def of_type(self, kind: str) -> Path | None:
        """The folder of a file reference's "type" (output, input, temp)."""
        return {"output": self.output, "input": self.input, "temp": self.temp}.get(str(kind or "output"))


def is_local(base_url: str) -> bool:
    host = (urlparse(base_url).hostname or "").lower()
    if host in LOCAL_NAMES:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _option(argv: list[str], name: str) -> str | None:
    """The value of --name (the last one wins, as argparse does), "--name value" or "--name=value"."""
    found = None
    for index, part in enumerate(argv):
        if part == name and index + 1 < len(argv):
            found = argv[index + 1]
        elif part.startswith(name + "="):
            found = part.split("=", 1)[1]
    return found


def resolve(root_dir: Path | str, argv: list[str] | None) -> Folders:
    """ComfyUI's folders for its command line `argv` (main.py's arguments), started in `root_dir`."""
    root = Path(os.path.expanduser(str(root_dir))).resolve()
    args = list(argv or [])

    def absolute(value: str) -> Path:
        path = Path(os.path.expanduser(value))
        return (path if path.is_absolute() else root / path).resolve()

    base = absolute(_option(args, "--base-directory")) if _option(args, "--base-directory") else root
    output = _option(args, "--output-directory")
    input_ = _option(args, "--input-directory")
    temp = _option(args, "--temp-directory")
    return Folders(output=absolute(output) if output else base / "output",
                   input=absolute(input_) if input_ else base / "input",
                   temp=absolute(temp) / "temp" if temp else base / "temp")


async def of_server(client, settings) -> Folders | None:
    """The folders of the configured ComfyUI (comfyui settings), None when it runs on another computer."""
    if not is_local(str(settings.base_url)):
        return None
    argv = await client.server_argv()
    return resolve(settings.root_dir, argv if argv is not None else ["main.py", *settings.extra_args])
