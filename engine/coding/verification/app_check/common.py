"""The app check's limits and patterns."""

from __future__ import annotations

import logging
import re

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from engine.coding.verification.app_check.launch import (
        RunningApp,
        free_port,
        launch_local,
        printed_urls,
        sandboxed_launcher,
        wait_until_ready,
    )
    from engine.coding.verification.app_check.browser import BrowserUnavailable, PageReport, inspect_page, same_origin
    from engine.coding.verification.app_check.detect import (
        AppSpec,
        configured_app,
        detect_app,
        is_frontend_file,
        static_file_spec,
    )
    from engine.coding.verification.app_check.run import AppCheckResult, run_app_check

logger = logging.getLogger("engine.coding.verification.app_check")

START_TIMEOUT_S = 60.0          # the app must answer within this (or the share of the budget left)
PAGE_TIMEOUT_S = 40.0           # opening + rendering the page at most
SETTLE_MIN_S = 1.0              # after the load event: time for late scripts and requests
SETTLE_MAX_S = 4.0
MIN_APP_BUDGET_S = 12.0         # no app check with less budget than this
WINDOW = (1280, 800)
MAX_ITEMS = 20
LOG_TAIL_CHARS = 3000
FRONTEND_SUFFIXES = {".html", ".htm", ".css", ".scss", ".sass", ".less", ".js", ".jsx", ".mjs", ".ts", ".tsx", ".vue",
                     ".svelte", ".astro", ".jinja", ".jinja2", ".j2", ".hbs", ".ejs", ".pug"}
FRONTEND_DIRS = {"templates", "static", "public", "assets", "components", "pages", "app", "src", "styles", "views"}
WEB_DEPENDENCIES = ("react", "react-dom", "vue", "svelte", "@sveltejs/kit", "next", "nuxt", "vite", "@angular/core",
                    "preact", "solid-js", "astro", "lit", "express", "koa", "fastify", "hono", "parcel",
                    "webpack-dev-server", "@remix-run/dev", "gatsby", "ember-source", "alpinejs", "htmx.org",
                    "react-scripts", "@vitejs/plugin-react", "http-server", "serve", "live-server")
NODE_SCRIPTS = ("dev", "start", "serve", "preview")
PYTHON_APP_FILES = ("app.py", "main.py", "server.py", "wsgi.py", "asgi.py", "application.py", "run.py", "api.py",
                    "app/__init__.py", "app/main.py", "src/app.py", "src/main.py")
STATIC_DIRS = (".", "public", "www", "site")
LOCAL_URL = re.compile(r"https?://(?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1?\])(?::\d+)?[^\s'\"<>]*")
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
LOOPBACK = {"localhost", "127.0.0.1", "0.0.0.0", "::1", "[::1]", "::"}
BLANK_PROBE = ("(() => { const b = document.body; if (!b) return {text: 0, media: 0, title: document.title || ''};"
               " const text = (b.innerText || '').trim().length;"
               " const media = b.querySelectorAll('img,svg,canvas,video,iframe,input,button,select,textarea,object,"
               "embed,picture').length;"
               " return {text, media, title: document.title || ''}; })()")


__all__ = ["AppCheckResult", "AppSpec", "BrowserUnavailable", "PageReport", "RunningApp", "configured_app", "detect_app",
           "free_port", "inspect_page", "is_frontend_file", "launch_local", "printed_urls", "run_app_check",
           "same_origin", "sandboxed_launcher", "static_file_spec", "wait_until_ready"]
