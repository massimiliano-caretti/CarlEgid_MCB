"""
Run and observe the user's web app: start it, open it in the headless browser, collect what went wrong, stop it.

Detection (detect_app), first match wins:
  configured  CarlEgid.md front matter `verification: {app: {command, url, ready_text}}` ({port} is replaced)
  node        package.json with a dev / start / serve / preview script and a web framework among the dependencies
              (node_modules must be there: CarlEgid never installs anything)
  django      manage.py that uses Django            (python manage.py runserver)
  flask       app.py / main.py / server.py / wsgi.py ... creating Flask(...)   (python -m flask --app M run)
  fastapi     the same files creating FastAPI(...)  (python -m uvicorn M:app)
  static      index.html at the root or in public/ www/ site/   (python -m http.server)

The app gets a free port (PORT environment variable and the framework's own option), runs in the background
(sandboxed by the launcher the agent passes), and is polled until its URL answers (bounded). The page is then
RENDERED (no click, no typing unless a user path is given) through the Chrome DevTools protocol of the headless browser
(engine/tools/web/headless_browser.py finds it): uncaught exceptions, console errors, failed same-origin requests
(4xx/5xx or network errors), whether the page is blank, and a screenshot. The app is always stopped.
With a user path (PC-8.14, user_path.py: open, click, type, press, expect...) the steps are followed after the
render and before the screenshot, each with its outcome (PageReport.steps).

    result = await run_app_check(root, python=sys.executable, screenshot_path=Path("shot.png"), budget_s=90)
    result.findings()   # app_error (uncaught errors / blank page: blocking; did not start: not blocking), app_warning
    result.to_card()    # data for the verification card (screenshot = registered file info when available)
"""
# ruff: noqa: F401

from __future__ import annotations

# Split by responsibility into: common, launch, browser, detect, run. Every name of the old module stays importable
# from here: its imports, then its definitions (re-exports).
import asyncio
import base64
import json
import logging
import os
import re
import secrets
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import urlsplit

from engine.coding.verification.app_check.common import (
    ANSI,
    BLANK_PROBE,
    FRONTEND_DIRS,
    FRONTEND_SUFFIXES,
    LOCAL_URL,
    LOG_TAIL_CHARS,
    LOOPBACK,
    MAX_ITEMS,
    MIN_APP_BUDGET_S,
    NODE_SCRIPTS,
    PAGE_TIMEOUT_S,
    PYTHON_APP_FILES,
    SETTLE_MAX_S,
    SETTLE_MIN_S,
    START_TIMEOUT_S,
    STATIC_DIRS,
    WEB_DEPENDENCIES,
    WINDOW,
    __all__,
    logger,
)
from engine.coding.verification.app_check.launch import (
    Launcher,
    RunningApp,
    _answers,
    free_port,
    launch_local,
    printed_urls,
    sandboxed_launcher,
    terminate,
    wait_until_ready,
)
from engine.coding.verification.app_check.browser import (
    BrowserUnavailable,
    PageReport,
    _Cdp,
    _console_text,
    _exception_text,
    _origin,
    inspect_page,
    same_origin,
)
from engine.coding.verification.app_check.detect import (
    AppSpec,
    _join,
    _node_app,
    _python_app,
    _static_app,
    configured_app,
    detect_app,
    is_frontend_file,
    static_file_spec,
)
from engine.coding.verification.app_check.run import (
    AppCheckResult,
    run_app_check,
)


# Names that tests patch: they live in ONE module (the one that defines them) and are always read from it, so a
# patch of that module is seen by every reader, here included (`from <this package> import name` reads it at call
# time through __getattr__).
_PATCHED = {
    "_devtools_url": "browser",
}


def __getattr__(name):
    if name in _PATCHED:
        import importlib
        return getattr(importlib.import_module(f"{__name__}.{_PATCHED[name]}"), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    return sorted(set(globals()) | set(_PATCHED))
