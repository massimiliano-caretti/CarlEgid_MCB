"""
The png export of the slides kind: a .zip with one picture of each slide (slide-01.png ...), taken by a headless
Chrome / Chromium that is already on this computer (never installed here; the same browser pdf.py prints with):
the export page is written once to a private temporary folder, and each picture opens it at #png-<n>, where a small
style shows that one slide alone at 1600 x 900. No network (a dead proxy), a throw-away profile, a time limit.

  missing_browser()                       None, or why the pictures cannot be made
  slides_zip(page_html, count, title)     ExportResult with the .zip
"""

from __future__ import annotations

import io
import subprocess
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from engine.assistant.artifacts.kinds.base import ExportResult, slug

WIDTH, HEIGHT = 1600, 900
MAX_PICTURES = 200
WORKERS = 4
TIMEOUT_S = 60
NO_BROWSER = ("Pictures of the slides need Chrome or Chromium, which is not installed here (CarlEgid never installs "
              "it by itself); the PDF export or the browser's Print work without it.")
ONE_SLIDE = """<style>
html.png-one, html.png-one body { margin: 0; background: #000; overflow: hidden; }
html.png-one .sl-root { min-height: 0; } html.png-one .sl-export-bar, html.png-one .sl-show { display: none !important; }
html.png-one .deck { display: block !important; max-width: none; padding: 0; margin: 0; }
html.png-one .deck > .slide { display: none; width: 100vw; box-shadow: none; }
html.png-one .deck > .slide.png-shown { display: block; }
</style>
<script>
(function () {
  var n = parseInt(String(location.hash).replace("#png-", ""), 10);
  if (isNaN(n)) return;
  document.documentElement.classList.add("png-one");
  document.addEventListener("DOMContentLoaded", function () {
    var all = document.querySelectorAll(".deck > .slide");
    if (all[n - 1]) all[n - 1].classList.add("png-shown");
  });
})();
</script>
"""


def _browser() -> str | None:
    from engine.tools.web.headless_browser import find_browser     # lazy: the web tools are a heavy import
    return find_browser()


def missing_browser() -> str | None:
    return None if _browser() else NO_BROWSER


def _shoot(browser: str, page: Path, number: int, folder: Path, runner) -> bytes | None:
    target = folder / f"slide-{number:03d}.png"
    command = [browser, "--headless", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
               f"--user-data-dir={folder / f'profile-{number}'}", "--proxy-server=127.0.0.1:9",
               "--proxy-bypass-list=<-loopback>", "--hide-scrollbars", f"--window-size={WIDTH},{HEIGHT}",
               "--virtual-time-budget=3000", f"--screenshot={target}", f"{page.as_uri()}#png-{number}"]
    try:
        runner(command, capture_output=True, timeout=TIMEOUT_S, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return target.read_bytes() if target.is_file() and target.stat().st_size else None


def slides_zip(page_html: str, count: int, title: str, runner=subprocess.run) -> ExportResult:
    browser = _browser()
    if not browser:
        return ExportResult(False, message=NO_BROWSER)
    count = max(1, min(count, MAX_PICTURES))
    width = max(2, len(str(count)))
    with tempfile.TemporaryDirectory(prefix="carlegid-slides-png-") as name:
        folder = Path(name)
        page = folder / "deck.html"
        page.write_text(page_html.replace("<head>", "<head>\n" + ONE_SLIDE, 1), encoding="utf-8")
        with ThreadPoolExecutor(WORKERS) as pool:
            pictures = list(pool.map(lambda n: _shoot(browser, page, n, folder, runner), range(1, count + 1)))
        if not any(pictures):
            return ExportResult(False, message="The browser made no picture of the slides")
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
            for number, data in enumerate(pictures, 1):
                if data:
                    archive.writestr(f"slide-{number:0{width}d}.png", data)
    return ExportResult(True, f"{slug(title, 'slides')}_slides.zip", "application/zip", out.getvalue())
