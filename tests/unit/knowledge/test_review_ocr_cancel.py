"""Review r8: a cancelled OCR / render command (indexing stopped, engine shutdown) does not leave its process running."""

import asyncio
import os
import shutil
import subprocess
import sys

import pytest

from engine.knowledge.ocr import _run


@pytest.mark.skipif(sys.platform.startswith("win") or not shutil.which("pgrep"), reason="POSIX process listing")
def test_cancelled_command_is_killed(tmp_path):
    marker = tmp_path / f"carlegid_review_r8_{os.getpid()}.py"
    marker.write_text("import time\ntime.sleep(60)\n")

    async def scenario():
        task = asyncio.create_task(_run([sys.executable, str(marker)], 120))
        await asyncio.sleep(0.5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.sleep(0.2)

    asyncio.run(scenario())
    found = subprocess.run(["pgrep", "-f", str(marker)], capture_output=True, text=True)
    if found.stdout.strip():                                   # clean up before failing
        subprocess.run(["pkill", "-f", str(marker)])
    assert not found.stdout.strip()
