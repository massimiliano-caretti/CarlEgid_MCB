"""
The "/" commands that need a real model, in the real interface on a staging copy pointed at the shared Ollama:
qwen3.5:4b only (an installed model; the other models stay invisible), the GPU lock held, never while someone chats on
the live CarlEgid (the run waits, and a step yields when a chat starts). About ten minutes of GPU.

  - /compact: a short chat summarised by its own model (the toast and the summary dialog);
  - /compact fallback: the model's context forced tiny (the proxy's /api/show), the summary cannot be written and
    the notice says that nothing was compacted (an error toast, no summary dialog);
  - /review: the uncommitted change of a small git repository reviewed (one reviewer);
  - /review-branch feature and /security-review feature: the review panel on a branch with a correctness bug and a
    shell injection (the dialog with the model, the seconds and the findings or "nothing to report").

    CARLEGID_TESTS_STAGING_MODEL=1 CARLEGID_GPU_LOCK=<gpu.lock> CARLEGID_STAGING_LOCK=<staging.lock> \\
        python -m pytest -q tests/interface/live/test_slash_commands_model.py

CARLEGID_STAGING_MODEL_DRY=1 runs the same steps against the fake Ollama (no GPU, no lock on it): it proves the
commands start and stop cleanly, the answers themselves are the fake's.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.request
from pathlib import Path

import pytest

playwright = pytest.importorskip("playwright.sync_api")

from tests.interface.live.conftest import shots_folder  # noqa: E402
from tests.interface.live.staging_app import (  # noqa: E402
    CHAT_MODEL, REAL_OLLAMA, StagingApp, gpu_lock, held, held_all, live_chats_active, staging_lock, wait_no_live_chat,
)
from tests.interface.live.test_slash_commands_staging import (  # noqa: E402
    BOX, TOP, close_dialog, conversation_id, dialog, new_context, open_app, shot, slash, toast,
)
from tests.interface.test_app_shell import _browser  # noqa: E402

DRY = os.environ.get("CARLEGID_STAGING_MODEL_DRY") == "1"
pytestmark = [
    pytest.mark.skipif(sys.platform != "linux", reason="the staging copy is started as on Linux"),
    pytest.mark.skipif(os.environ.get("CARLEGID_TESTS_STAGING_MODEL") != "1",
                       reason="needs qwen3.5:4b on the GPU: CARLEGID_TESTS_STAGING_MODEL=1 runs it"),
]
TURN_S = 180                 # one short answer of a 4B model, thinking included
REVIEW_S = 420               # a review panel: reviewers, then the re-check
GPU_BUDGET_S = 25 * 60       # the GPU is shared: a step that would start after this is skipped (the run stays < 30 min)
STATE: dict = {}
INJECTION = ("import subprocess\n\n\ndef archive(name):\n    subprocess.run(f\"tar czf {name}.tgz data\", shell=True)\n")


def ollama_loaded() -> set[str]:
    try:
        with urllib.request.urlopen(REAL_OLLAMA + "/api/ps", timeout=5) as answer:
            return {m.get("name") for m in json.loads(answer.read()).get("models", [])}
    except OSError:
        return set()


def unload_if_ours(loaded_before: set[str]) -> None:
    """The chat model unloaded at the end when this run loaded it and nobody chats on the live app now."""
    if CHAT_MODEL in loaded_before or CHAT_MODEL not in ollama_loaded() or live_chats_active():
        return
    request = urllib.request.Request(REAL_OLLAMA + "/api/generate", method="POST",
                                     data=json.dumps({"model": CHAT_MODEL, "keep_alive": 0}).encode())
    with urllib.request.urlopen(request, timeout=60):
        pass


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    base = Path(os.environ.get("CARLEGID_STAGING_DIR") or tmp_path_factory.mktemp("staging")) / "model"
    if base.exists():
        import shutil
        shutil.rmtree(base)
    base.mkdir(parents=True)
    if DRY:
        with held(staging_lock(), "staging"):
            staging = StagingApp(base)
            try:
                yield staging.start()
            finally:
                staging.stop()
        return
    # both locks taken together: never the staging copy held while waiting for the GPU (nor the other way round)
    with held_all([(staging_lock(), "staging"), (gpu_lock(), "GPU")]):
        if not wait_no_live_chat():
            pytest.skip("someone is chatting on the live CarlEgid: the GPU is theirs")
        loaded_before = ollama_loaded()
        STATE["gpu_since"] = time.monotonic()
        staging = StagingApp(base, real_model=True)
        try:
            yield staging.start()
        finally:
            staging.stop()
            unload_if_ours(loaded_before)


@pytest.fixture(scope="module")
def page(app):
    make_branches(app)
    with playwright.sync_playwright() as p:
        browser = _browser(p)
        context = new_context(browser, app)
        opened = context.new_page()
        open_app(opened, app)
        yield opened
        context.close()
        browser.close()


@pytest.fixture(autouse=True)
def yield_to_the_owner():
    """Before each step: nobody chats on the live app (the GPU is shared); waits up to ten minutes, else skips."""
    if not DRY and not wait_no_live_chat():
        pytest.skip("a chat started on the live CarlEgid: the step yields the GPU")
    if not DRY and time.monotonic() - STATE.get("gpu_since", time.monotonic()) > GPU_BUDGET_S:
        pytest.skip("the GPU budget of this run is spent: the step is left for another run")


def make_branches(app) -> None:
    """A branch "feature" with a correctness bug and a shell injection; on main, an uncommitted off-by-one."""
    app.git("checkout", "-q", "-b", "feature")
    (app.project / "calc.py").write_text(
        "def average(values):\n    return sum(values) / len(values) + 1\n\n\n"
        "def scale(values, factor):\n    return [value * factor for value in values]\n", encoding="utf-8")
    (app.project / "backup.py").write_text(INJECTION, encoding="utf-8")
    app.git("add", "-A")
    app.git("commit", "-q", "-m", "Archive helper")
    app.git("checkout", "-q", "main")
    (app.project / "calc.py").write_text(
        "def average(values):\n    return sum(values) / (len(values) - 1)\n\n\n"
        "def scale(values, factor):\n    return [value * factor for value in values]\n", encoding="utf-8")


def turn(page, text: str) -> None:
    """Sends a message and waits for the end of the answer (the Stop button gone, a new answer drawn)."""
    answers = page.locator("#chat-column .message-actions").count()
    page.fill(BOX, text)
    page.press(BOX, "Enter")
    page.wait_for_selector(".stop-button", state="visible", timeout=30000)
    page.wait_for_selector(".stop-button", state="hidden", timeout=TURN_S * 1000)
    page.wait_for_function(f"() => document.querySelectorAll('#chat-column .message-actions').length > {answers}",
                           timeout=30000)


# --------------------------------------------------------------------------- #
# /compact
# --------------------------------------------------------------------------- #

def test_compact(page, app):
    """/compact on qwen3.5:4b: the conversation summarised, the summary shown, the messages kept"""
    started = time.monotonic()
    for question in ("In one sentence: what is a Python list?", "In one sentence: and a tuple?",
                     "In one sentence: when do I choose a tuple over a list?"):
        turn(page, question)
    STATE["plain"] = conversation_id(page)
    before = len(app.conversation(STATE["plain"])["messages"])
    slash(page, "compact")
    box = dialog(page, "Conversation summary")
    text = box.inner_text()
    assert "Conversation compacted" in text, text[:500]
    assert len(box.locator(".compact-summary").inner_text().strip()) > 20 or DRY   # the fake writes "Fresh."
    assert len(app.conversation(STATE["plain"])["messages"]) == before         # nothing deleted
    summary = app.api("GET", f"/api/conversations/{STATE['plain']}/summary")
    assert summary.get("compacted_seq"), summary
    shot(page, "m1_compact")
    close_dialog(page)
    STATE["compact_s"] = round(time.monotonic() - started)


def test_compact_fallback(page, app):
    """/compact fallback: a context too small for the summary, nothing compacted and the notice says so"""
    turn(page, "In one sentence: is a tuple hashable?")
    app.front.tiny_context = 256
    try:
        app.api("POST", "/api/models/refresh")
        floor = app.api("GET", f"/api/conversations/{STATE['plain']}/summary")["compacted_seq"]
        slash(page, "compact")
        page.wait_for_selector(".toast:has-text('nothing was compacted')", timeout=TURN_S * 1000)
        shot(page, "m2_compact_fallback")
        # the summary of the first /compact is still the one the next turns start from: shown with the notice
        box = dialog(page, "Conversation summary")
        assert "nothing was compacted" in box.inner_text()
        assert app.api("GET", f"/api/conversations/{STATE['plain']}/summary")["compacted_seq"] == floor
        close_dialog(page)
    finally:
        app.front.tiny_context = None
        app.api("POST", "/api/models/refresh")


# --------------------------------------------------------------------------- #
# Reviews on a small git repository
# --------------------------------------------------------------------------- #

def test_review_my_diff(page, app):
    """/review: the uncommitted off-by-one of main reviewed by the independent reviewer"""
    page.click("#new-chat")
    turn(page, "Reply only: ready.")
    STATE["code"] = conversation_id(page)
    app.open_project(STATE["code"])
    open_app(page, app, f"#/c/{STATE['code']}")
    started = time.monotonic()
    slash(page, "review")
    box = dialog(page, "Review my diff")
    page.wait_for_selector(f"{TOP} p.muted:has-text('CarlEgid found'), {TOP} .error-box", timeout=REVIEW_S * 1000)
    text = box.inner_text()
    assert "CarlEgid found" in text and f"({CHAT_MODEL}," in text, text[:800]      # the chat's model, not "auto"
    STATE["review"] = {"seconds": round(time.monotonic() - started), "text": text[:600]}
    shot(page, "m3_review")
    close_dialog(page)


def panel_review(page, command: str, title: str, name: str) -> dict:
    started = time.monotonic()
    slash(page, command, "feature")
    box = dialog(page, title)
    page.wait_for_selector(f"{TOP} .dialog-body p.muted:has-text(' s')", timeout=REVIEW_S * 1000)
    page.wait_for_function(f"() => !document.querySelector({json.dumps(TOP)}).innerText.includes('reading the changes')",
                           timeout=REVIEW_S * 1000)
    text = box.inner_text()
    assert "could not run" not in text and "RuntimeError" not in text, text[:800]   # every reviewer ran
    assert CHAT_MODEL in text or DRY, text[:800]
    findings = box.locator(".verification-finding").count()
    shot(page, name)
    close_dialog(page)
    return {"seconds": round(time.monotonic() - started), "findings": findings, "text": text[:600]}


def test_review_branch(page, app):
    """/review-branch feature: the review panel (correctness, security, simplification) on the branch"""
    STATE["review_branch"] = panel_review(page, "review-branch", "Review of feature", "m4_review_branch")


def test_security_review(page, app):
    """/security-review feature: the security reviewer and the security tools on the branch"""
    STATE["security_review"] = panel_review(page, "security-review", "Security review", "m5_security_review")
    (shots_folder() / "model_steps.json").write_text(json.dumps(STATE, indent=1) + "\n", encoding="utf-8")
