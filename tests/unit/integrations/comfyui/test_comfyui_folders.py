"""
ComfyUI's folders as ComfyUI computes them (engine/integrations/comfyui/folders.py) and the client calls a temporary
chat's run adds (engine/integrations/comfyui/comfyui_client.py: an upload into a subfolder, the command line, the
prompt forgotten), against the fake server of tests/support/fake_comfyui.py.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from engine.integrations.comfyui.comfyui_client import ComfyUIClient
from tests.support.fake_comfyui import FakeComfyUI


def test_the_folders_follow_comfyuis_own_rules(tmp_path):
    from engine.integrations.comfyui.folders import is_local, resolve

    root = tmp_path / "ComfyUI"
    plain = resolve(root, ["main.py", "--lowvram"])
    assert (plain.output, plain.input, plain.temp) == (root / "output", root / "input", root / "temp")
    moved = resolve(root, ["main.py", "--base-directory", str(tmp_path / "b"), "--output-directory=out",
                           "--temp-directory", "/var/t"])
    assert moved.output == (root / "out").resolve() and moved.input == tmp_path / "b" / "input"
    assert moved.temp == Path("/var/t/temp")
    assert is_local("http://127.0.0.1:8188") and is_local("http://localhost:8188") and is_local("http://[::1]:8188")
    assert not is_local("http://192.168.1.5:8188")


def test_the_client_uploads_into_a_subfolder_reads_the_command_line_and_forgets_a_prompt(tmp_path):
    picture = tmp_path / "photo.png"
    picture.write_bytes(b"\x89PNG")
    with FakeComfyUI(tmp_path / "ComfyUI") as comfy:
        client = ComfyUIClient(comfy.url)

        async def go():
            plain = await client.upload_image(picture)
            nested = await client.upload_image(picture, subfolder="carlegid_tmp_" + "a" * 32)
            argv = await client.server_argv()
            comfy.history["p1"] = {}
            return plain, nested, argv, await client.forget_prompt("p1")
        plain, nested, argv, forgotten = asyncio.run(go())
    assert plain == "photo.png" and nested == "carlegid_tmp_" + "a" * 32 + "/photo.png"
    assert (comfy.base / "input" / nested).is_file() and argv[-1] == str(comfy.base)
    assert forgotten is True and comfy.history == {} and comfy.deleted == ["p1"]


def test_the_client_says_when_comfyui_does_not_answer():
    from tests.support.network_guard import refused_url

    client = ComfyUIClient(refused_url())                       # a stopped server's port (the guard allows it)
    assert asyncio.run(client.server_argv()) is None and asyncio.run(client.forget_prompt("p")) is False
