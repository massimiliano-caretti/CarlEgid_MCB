"""
The "/" commands and the chat features of 2026-10-09 in the real interface, driven by a scripted headless Chromium on
a staging copy of CarlEgid (tests/interface/live/staging_app.py: ports 8783-8785, its own fresh data folder, the
staging lock held, the fake Ollama of the fresh-install check behind a proxy). No model, no GPU, no human.

Covered: /rename, /context, /status, /doctor, /export (Markdown downloaded), /fork; on a chat with a code project (a
small git repository in the staging HOME): /init (the draft written), @file / @folder mentions (the files' text
reaches the model), /rewind (the files undone, then the conversation restarted from a message), edit_notebook on a
real .ipynb, the math tool and the formulas drawn by KaTeX, /add-dir, /worktree merge and discard, output styles
(/style: the directive reaches the system prompt), the memory clock's countdown, vim mode, a rebound shortcut and
the owner's status line script.

    CARLEGID_TESTS_STAGING=1 python -m pytest -q tests/interface/live/test_slash_commands_staging.py

The pass / fail table and the screenshots go to $CARLEGID_STAGING_SHOTS (tests/interface/live/conftest.py).
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

import pytest

playwright = pytest.importorskip("playwright.sync_api")

from tests.interface.live.conftest import shots_folder  # noqa: E402
from tests.interface.live.staging_app import StagingApp, held, staging_lock  # noqa: E402
from tests.interface.test_app_shell import _browser  # noqa: E402

pytestmark = [
    pytest.mark.skipif(sys.platform != "linux", reason="the staging copy is started as on Linux"),
    pytest.mark.skipif(os.environ.get("CARLEGID_TESTS_STAGING") != "1"
                       and os.environ.get("CARLEGID_TESTS_STAGING_MODEL") != "1",
                       reason="a staging check: CARLEGID_TESTS_STAGING=1 runs it"),
]

TOKEN_KEY = "carlegid.sessionToken"
PREFERENCES_KEY = "carlegid.preferences"
SEEN = {"appearanceWelcomed": True, "modelGuideShown": True, "genderAsked": True}
BOX = "textarea[aria-label='Message']"
TOP = "#dialog-layer > .dialog-backdrop:last-child > .dialog"
NOTEBOOK_SOURCE = "total = sum(range(5))\nprint(total)\n"
SCRIPTS = {
    "T47WRITE": [{"tools": ["write_file"], "args": {"write_file": {"path": "notes.txt", "content": "first note\n"}}},
                 {"text": "notes.txt written."}],
    "T47NOTEBOOK": [{"tools": ["read_file"], "args": {"read_file": {"path": "analysis.ipynb"}}},
                    {"tools": ["edit_notebook"], "args": {"edit_notebook": {
        "path": "analysis.ipynb", "action": "edit", "cell": 1, "source": NOTEBOOK_SOURCE}}},
                    {"text": "The first cell of the notebook now sums the range."}],
    "T47MATH": [{"tools": ["math"], "args": {"math": {"operation": "solve", "expression": "x^2 = 4", "variable": "x"}}},
                {"text": "The roots are $$x = \\pm 2$$ and inline $a^2 + b^2 = c^2$."}],
    "T47MERGE": [{"tools": ["write_file"], "args": {"write_file": {"path": "merged.txt", "content": "kept\n"}}},
                 {"text": "merged.txt written in the worktree."}],
    "T47DISCARD": [{"tools": ["write_file"], "args": {"write_file": {"path": "discarded.txt", "content": "gone\n"}}},
                   {"text": "discarded.txt written in the worktree."}],
    "T47MENTION": [{"text": "Both mentions read."}],
    "T47STYLE": [{"text": "Styled answer."}],
}
STATE: dict = {}


# --------------------------------------------------------------------------- #
# The staging copy, the browser, the helpers
# --------------------------------------------------------------------------- #

@pytest.fixture(scope="module")
def app(tmp_path_factory):
    base = Path(os.environ.get("CARLEGID_STAGING_DIR") or tmp_path_factory.mktemp("staging")) / "fake"
    if base.exists():
        import shutil
        shutil.rmtree(base)
    base.mkdir(parents=True)
    with held(staging_lock(), "staging"):
        staging = StagingApp(base, scripts=SCRIPTS)
        try:
            staging.start()
            yield staging
        finally:
            staging.stop()


@pytest.fixture(scope="module")
def shots() -> Path:
    return shots_folder()


@pytest.fixture(scope="module")
def browser():
    with playwright.sync_playwright() as p:
        launched = _browser(p)
        yield launched
        launched.close()


def new_context(browser, app, preferences: dict | None = None):
    context = browser.new_context(viewport={"width": 1280, "height": 900}, locale="en-US", accept_downloads=True)
    context.add_init_script(f"""
      try {{
        if (!localStorage.getItem({json.dumps(TOKEN_KEY)})) localStorage.setItem({json.dumps(TOKEN_KEY)}, {json.dumps(app.token)});
        const stored = JSON.parse(localStorage.getItem({json.dumps(PREFERENCES_KEY)}) || "{{}}");
        localStorage.setItem({json.dumps(PREFERENCES_KEY)}, JSON.stringify({{ ...stored, ...{json.dumps({**SEEN, **(preferences or {})})} }}));
      }} catch (_) {{}}
    """)
    return context


@pytest.fixture(scope="module")
def page(browser, app):
    context = new_context(browser, app)
    opened = context.new_page()
    errors: list[str] = []
    opened.on("pageerror", lambda error: errors.append(str(error)))
    open_app(opened, app)
    STATE["errors"] = errors
    yield opened
    context.close()


def open_app(page, app, hash_part: str = "") -> None:
    """The page (re)loaded at `hash_part`: a fresh state, also when only the hash would change."""
    same_page = page.url.split("#")[0] == app.base_url
    page.goto(app.base_url + hash_part)
    if same_page:
        page.reload()
    page.wait_for_selector("#account-area :text('@smoke.owner')", timeout=30000)
    page.wait_for_selector(BOX, timeout=15000)
    if hash_part:                                       # the chat itself loaded (its messages drawn)
        page.wait_for_selector(".conversation-item.active", timeout=15000)
        page.wait_for_selector("#chat-column .message-actions", timeout=15000)
    try:
        page.wait_for_load_state("networkidle", timeout=10000)
    except playwright.TimeoutError:
        pass                                            # a poll in flight: the page is up anyway


def shot(page, name: str) -> None:
    page.screenshot(path=str(shots_folder() / f"{name}.png"))


def conversation_id(page) -> str:
    match = re.search(r"#/c/([^/?]+)", page.url)
    assert match, f"no chat open: {page.url}"
    return match.group(1)


def send(page, text: str, answer: str, timeout: float = 60000) -> None:
    """Types a message, sends it, approves what the turn asks, waits for `answer` in the chat."""
    page.fill(BOX, text)
    page.press(BOX, "Enter")
    deadline = time.monotonic() + timeout / 1000
    while time.monotonic() < deadline:
        if page.locator(f"#chat-column :text({json.dumps(answer)})").count():
            break
        allow = page.locator("button:text-is('Always allow in this chat')")
        if allow.count():
            allow.first.click()
        page.wait_for_timeout(300)
    else:
        raise AssertionError(f"no answer {answer!r} after {text!r}")
    page.wait_for_selector(".stop-button", state="hidden", timeout=30000)


def slash(page, name: str, argument: str | None = None) -> None:
    """Chooses "/name" in the menu (its own row, not the first match), with a free-text argument when given."""
    page.fill(BOX, f"/{name}")
    item = page.locator(f".slash-menu .slash-item:has(.slash-name:text-is('/{name}'))")
    item.wait_for(timeout=5000)
    item.click()
    if argument is not None:
        page.fill(BOX, f"/{name} {argument}")
        page.press(BOX, "Enter")


def dialog(page, title: str):
    page.wait_for_selector(f"{TOP} h2:text-is({json.dumps(title)})", timeout=30000)
    return page.locator(TOP)


def close_dialog(page) -> None:
    page.click(f"{TOP} .dialog-header button[aria-label='Close']")
    page.wait_for_timeout(200)


def toast(page, text: str, timeout: float = 30000) -> None:
    page.wait_for_selector(f".toast:has-text({json.dumps(text)})", timeout=timeout)


# --------------------------------------------------------------------------- #
# A plain chat
# --------------------------------------------------------------------------- #

def test_rename(page, app):
    """/rename: the chat takes the typed name (sidebar, title, engine)"""
    send(page, "Hello from the staging check", "Fresh.")
    STATE["plain"] = conversation_id(page)
    slash(page, "rename", "Budget 2026")
    page.wait_for_selector(".conversation-item.active .conversation-title:has-text('Budget 2026')", timeout=10000)
    assert app.conversation(STATE["plain"])["title"] == "Budget 2026"
    shot(page, "01_rename")


def test_context(page, app):
    """/context: the last request broken down by part, with the total and the window"""
    slash(page, "context")
    box = dialog(page, "Context in use")
    box.locator("strong:text-is('Total')").wait_for(timeout=15000)
    for part in ("System prompt", "Conversation"):
        assert box.locator(f"td:text-is({json.dumps(part)})").count() == 1, part
    assert "Context window" in box.inner_text()
    assert "null" not in box.inner_text()                      # an empty optional line once drew the word "null"
    shot(page, "02_context")
    close_dialog(page)


def test_status(page, app):
    """/status: engine and Ollama reachable, the model of the answers named"""
    slash(page, "status")
    box = dialog(page, "Status")
    box.locator("td:text-is('Engine')").wait_for(timeout=15000)
    text = box.inner_text()
    assert re.search(r"Engine\s+running", text) and re.search(r"Ollama\s+ok", text), text
    shot(page, "03_status")
    close_dialog(page)


def test_doctor(page, app):
    """/doctor: the health checks run at once, no model used"""
    slash(page, "doctor")
    box = dialog(page, "Health")
    page.wait_for_function(f"() => document.querySelector({json.dumps(TOP)}).innerText.length > 200", timeout=60000)
    assert "Ollama" in box.inner_text()
    shot(page, "04_doctor")
    close_dialog(page)


def test_export(page, app, tmp_path):
    """/export: the Markdown file is downloaded with the chat's messages"""
    slash(page, "export")
    box = dialog(page, "Export the chat")
    with page.expect_download(timeout=30000) as download:
        box.locator("button:text-is('Markdown')").click()
    target = tmp_path / "chat.md"
    download.value.save_as(target)
    text = target.read_text(encoding="utf-8")
    assert "Hello from the staging check" in text and "Fresh." in text, text[:500]


def test_fork(page, app):
    """/fork: a new chat with the conversation up to the last answer, the source unchanged"""
    slash(page, "fork", "Budget fork")
    page.wait_for_function(f"() => !location.hash.includes({json.dumps(STATE['plain'])}) && location.hash.startsWith('#/c/')",
                           timeout=15000)
    fork = conversation_id(page)
    assert fork != STATE["plain"]
    copied = app.conversation(fork)
    assert copied["title"] == "Budget fork"
    assert [m["content"] for m in copied["messages"] if m["role"] == "user"] == ["Hello from the staging check"]
    assert len(app.conversation(STATE["plain"])["messages"]) == len(copied["messages"])
    shot(page, "05_fork")


def test_output_style(page, app):
    """/style: the chosen output style's directive reaches the system prompt of the next turn"""
    slash(page, "style", "explanatory")
    toast(page, "Output style: Explanatory")
    send(page, "T47STYLE explain a list comprehension", "Styled answer.")
    payload = app.front.last_chat("T47STYLE")
    system = " ".join(str(m.get("content")) for m in payload["messages"] if m.get("role") == "system")
    assert '"Insight" notes' in system
    slash(page, "style", "default")


# --------------------------------------------------------------------------- #
# A chat on a code project
# --------------------------------------------------------------------------- #

def test_project_chat_and_init(page, app):
    """/init: the CarlEgid.md draft of the open project, shown as a diff and written on confirm"""
    page.click("#new-chat") if page.locator("#new-chat").count() else page.keyboard.press("Control+Shift+O")
    send(page, "Hello project", "Fresh.")
    STATE["code"] = conversation_id(page)
    app.open_project(STATE["code"])
    open_app(page, app, f"#/c/{STATE['code']}")
    slash(page, "init")
    box = dialog(page, "Draft CarlEgid.md")
    box.locator(".proposal-card button:text-is('Write it')").wait_for(timeout=120000)
    shot(page, "06_init_draft")
    box.locator(".proposal-card button:text-is('Write it')").click()
    toast(page, "Project knowledge updated")
    assert (app.project / "CarlEgid.md").is_file()
    close_dialog(page)


def test_file_and_folder_mentions(page, app):
    """@file / @folder: chosen from the menu, their text goes with the message"""
    page.click(BOX)
    page.keyboard.type("T47MENTION read @file:cal")
    page.locator(".slash-menu .slash-item:has(.slash-name:text('calc.py'))").first.click()
    page.keyboard.type(" and @folder:do")
    page.locator(".slash-menu .slash-item:has(.slash-name:text('docs'))").first.click()
    value = page.input_value(BOX)
    assert "@file:calc.py" in value and "@folder:docs" in value, value
    page.press(BOX, "Enter")
    page.wait_for_selector("#chat-column :text('Both mentions read.')", timeout=60000)
    sent = json.dumps(app.front.last_chat("T47MENTION"))
    assert "def average" in sent and "usage.md" in sent
    shot(page, "07_mentions")


def test_rewind(page, app):
    """/rewind: the files of a turn undone, then the conversation restarted from that message"""
    send(page, "T47WRITE write the notes file", "notes.txt written.")
    assert (app.project / "notes.txt").read_text() == "first note\n"
    slash(page, "rewind")
    box = dialog(page, "Rewind")
    row = box.locator(".memory-item:has-text('T47WRITE write the notes file')")
    shot(page, "08_rewind")
    row.locator("button:text-is('Undo the files from here')").click()
    page.locator(f"{TOP} button:text-is('Undo')").click()
    toast(page, "files restored")
    assert not (app.project / "notes.txt").exists()
    box = page.locator(".dialog:has(h2:text-is('Rewind'))")
    box.locator(".memory-item:has-text('T47WRITE write the notes file') button:text-is('Restart the conversation from here')").click()
    page.wait_for_function(f"() => document.querySelector({json.dumps(BOX)}).value.includes('T47WRITE')", timeout=10000)
    page.keyboard.press("Escape")


def test_edit_notebook(page, app):
    """edit_notebook on a real .ipynb: the cell replaced, the notebook still valid"""
    page.fill(BOX, "")
    send(page, "T47NOTEBOOK change the first cell of the notebook analysis.ipynb", "now sums the range")
    results = app.front.tool_results("T47NOTEBOOK", "edit_notebook")
    assert results and results[-1].startswith("Notebook edited"), results
    notebook = json.loads((app.project / "analysis.ipynb").read_text(encoding="utf-8"))
    assert "".join(notebook["cells"][0]["source"]) == NOTEBOOK_SOURCE
    assert notebook["nbformat"] == 4
    shot(page, "09_notebook")


def test_math_and_formulas(page, app):
    """math: the tool solves the equation and the formulas of the answer are drawn by KaTeX"""
    send(page, "T47MATH solve the equation x^2 = 4", "The roots are")
    page.wait_for_selector(".katex", timeout=10000)
    assert page.locator(".katex-display").count() >= 1
    results = app.front.tool_results("T47MATH", "math")
    assert results and not results[-1].startswith("ERROR") and "-2" in results[-1], results
    shot(page, "10_math")


def test_add_dir(page, app):
    """/add-dir: a second folder added to the chat, listed, then removed"""
    extra = app.home / "extra"
    extra.mkdir(exist_ok=True)
    slash(page, "add-dir", str(extra))
    box = dialog(page, "Folders of the chat")
    box.locator(f"code:text-is({json.dumps(str(extra))})").wait_for(timeout=10000)
    state = app.api("GET", f"/api/conversations/{STATE['code']}/folders")
    assert str(extra) in state["folders"]
    shot(page, "11_add_dir")
    box.locator("button:text-is('Remove')").click()
    box.locator("li:text-is('No added folder')").wait_for(timeout=10000)
    close_dialog(page)


def worktree_round(page, app, marker: str, file: str, merge: bool) -> None:
    slash(page, "worktree")
    box = dialog(page, "Isolated worktree")
    box.locator("button:text-is('Start')").click()
    toast(page, "isolated worktree")
    page.wait_for_selector(f"{TOP} h3:has-text('Files changed')", timeout=15000)     # the dialog opened again, active
    close_dialog(page)
    send(page, f"{marker} write the file", f"{file} written in the worktree.")
    assert not (app.project / file).exists()                 # written in the copy, the project untouched
    slash(page, "worktree")
    box = dialog(page, "Isolated worktree")
    box.locator(f"code:text-is({json.dumps(file)})").wait_for(timeout=10000)
    shot(page, f"12_worktree_{'merge' if merge else 'discard'}")
    box.locator(f"button:text-is({json.dumps('Merge and close' if merge else 'Discard')})").click()
    page.locator(f"{TOP} button:text-is({json.dumps('Merge' if merge else 'Discard')})").click()
    toast(page, "1 files merged" if merge else "Worktree discarded")
    page.wait_for_selector(f"{TOP} button:text-is('Start')", timeout=15000)          # opened again, inactive
    close_dialog(page)


def test_worktree_merge(page, app):
    """/worktree merge: a file written in the isolated copy reaches the project only on Merge"""
    worktree_round(page, app, "T47MERGE", "merged.txt", merge=True)
    assert (app.project / "merged.txt").read_text() == "kept\n"


def test_worktree_discard(page, app):
    """/worktree discard: the copy goes away, the project never gets its file"""
    worktree_round(page, app, "T47DISCARD", "discarded.txt", merge=False)
    assert not (app.project / "discarded.txt").exists()
    assert app.api("GET", f"/api/conversations/{STATE['code']}/worktree").get("active") is False


# --------------------------------------------------------------------------- #
# The chat bar and the page
# --------------------------------------------------------------------------- #

def test_memory_clock_countdown(page, app):
    """memory clock: the model's unload time counts down second by second"""
    app.front.loaded_for_s = 75
    open_app(page, app, f"#/c/{STATE['code']}")
    label = page.locator(".memory-clock .memory-text")
    page.wait_for_function("() => /^\\d+s$/.test(document.querySelector('.memory-clock .memory-text')?.textContent || '')",
                           timeout=40000)
    first = int(label.inner_text().rstrip("s"))
    page.wait_for_timeout(3000)
    second = int(label.inner_text().rstrip("s"))
    assert 0 < second < first <= 60, (first, second)
    shot(page, "13_memory_clock")
    app.front.loaded_for_s = None


def test_status_line(browser, app):
    """status line: the chosen items (model, git branch, the owner's script's first line) under the message box"""
    context = new_context(browser, app, {"statusLine": ["model", "branch", "script"]})
    try:
        page = context.new_page()
        open_app(page, app, f"#/c/{STATE['code']}")
        page.wait_for_selector(".status-item.status-script:text-is('staging-status-line-ok')", timeout=30000)
        page.wait_for_selector(".status-item.status-branch:text-is('⎇ main')", timeout=10000)
        assert page.locator(".status-item.status-model").inner_text()
        shot(page, "14_status_line")
    finally:
        context.close()


def test_vim_mode_and_rebound_shortcut(browser, app):
    """vim mode (Esc, 0, dw, x) and a rebound shortcut (new chat on Ctrl+Alt+N, the old keys no longer)"""
    context = new_context(browser, app, {"vimMode": True, "keybindings": {"newChat": "Ctrl+Alt+N"}})
    try:
        page = context.new_page()
        open_app(page, app, f"#/c/{STATE['plain']}")
        page.click(BOX)
        page.keyboard.type("hello brave world")
        page.keyboard.press("Escape")
        page.keyboard.type("0dw")
        assert page.input_value(BOX) == "brave world"
        page.keyboard.type("x")
        assert page.input_value(BOX) == "rave world"
        page.keyboard.type("A!")
        assert page.input_value(BOX) == "rave world!"
        shot(page, "15_vim")
        page.fill(BOX, "")
        page.locator("body").click(position={"x": 5, "y": 5})
        page.keyboard.press("Control+Shift+O")
        page.wait_for_timeout(800)
        assert STATE["plain"] in page.url                       # the default keys do nothing any more
        page.keyboard.press("Control+Alt+N")
        page.wait_for_function("() => !location.hash.startsWith('#/c/')", timeout=5000)
    finally:
        context.close()


def test_no_page_errors(page, app):
    """the page logged no JavaScript error during the checks"""
    assert not STATE.get("errors"), STATE.get("errors")
    assert not app.front.refused, app.front.refused
