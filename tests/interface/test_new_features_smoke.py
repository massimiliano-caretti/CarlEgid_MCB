"""
T33: the web interface of the new features, opened in headless Chromium against a throwaway CarlEgid
(tests/interface/smoke_app.py: the export tree copied into a temporary folder, the fake Ollama of the fresh-install
check, the engine offline on scratch ports, the page's server forwarding /api/). The live app is never touched.

For each panel: it opens, its elements are there, the expected controls work, and the page logs no JavaScript error
and gets no 4xx / 5xx on a GET (no 5xx at all):
  - the first-run guide with no chat model (only the embedding model installed), its Refresh once the model is
    pulled, then the first start's appearance step;
  - Settings > Health (the checks, the operations view, the model guide), Coding clients (copy a configuration, test
    the connection), API keys (create, revoke), Webhooks (add, remove), Packages (export, catalog, import dialogs);
  - the share dialog (create the link, copy it, the list of my links, revoke), the project toolbox (a preset and a tool
    group saved with the new project), "Try N approaches" (the message carries the attempts, the selector resets);
  - the document inspector (a folder indexed, a file's chunks) and "Test a query";
  - the library: an agent file imported, "Use", export and "@name" in the box; a saved prompt with variables, its
    form and "/name"; a recipe checked.
Screenshots go to $CARLEGID_SMOKE_SHOTS (default: the test's temporary folder). About two minutes;
CARLEGID_TESTS_UI_SMOKE=0 (or -m "not ui_smoke") leaves it out; skipped without Playwright or a browser.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

playwright = pytest.importorskip("playwright.sync_api")

from tests.interface.smoke_app import SmokeApp  # noqa: E402
from tests.interface.test_app_shell import _browser  # noqa: E402

pytestmark = [
    pytest.mark.ui_smoke,
    pytest.mark.skipif(sys.platform != "linux", reason="the throwaway engine is started as on Linux"),
    pytest.mark.skipif(os.environ.get("CARLEGID_TESTS_UI_SMOKE") == "0", reason="CARLEGID_TESTS_UI_SMOKE=0"),
]

TOKEN_KEY = "carlegid.sessionToken"
PREFERENCES_KEY = "carlegid.preferences"
# The first start's dialogs already seen (the first-run test sees them itself, in its own browser context)
SEEN = {"appearanceWelcomed": True, "modelGuideShown": True, "genderAsked": True}
DIALOG = ".dialog"
TOP = "#dialog-layer > .dialog-backdrop:last-child > .dialog"     # the dialog in the foreground
RECIPE = """title: Make report
instructions: Always write plain text.
prompt: Write report.md with the word {{ word }}
parameters:
  - {key: word, input_type: string, requirement: required}
extensions:
  - {type: builtin, name: developer}
retry:
  max_retries: 2
  checks:
    - {type: shell, command: grep -q hello report.md}
"""
AGENT_FILE = "---\nname: smoke-helper\ndescription: answers the smoke test\ntools: [Read]\n---\nAnswer briefly.\n"
NOTE = "# Garden\n\nThe garden pump needs a new seal every 18 months.\n\n## Shed\n\nThe spare seal is in the shed.\n"


# --------------------------------------------------------------------------- #
# The throwaway app, the browser, the watch on each page
# --------------------------------------------------------------------------- #

@pytest.fixture(scope="module")
def app(tmp_path_factory):
    smoke = SmokeApp(tmp_path_factory.mktemp("ui smoke"))
    smoke.fake.chat_installed = False                  # a new computer: only the embedding model is pulled
    try:
        smoke.start()
    except Exception:
        smoke.stop()
        raise
    yield smoke
    smoke.stop()


@pytest.fixture(scope="module")
def shots(tmp_path_factory) -> Path:
    folder = Path(os.environ.get("CARLEGID_SMOKE_SHOTS") or tmp_path_factory.mktemp("smoke shots"))
    folder.mkdir(parents=True, exist_ok=True)
    return folder


@pytest.fixture(scope="module")
def browser():
    with playwright.sync_playwright() as p:
        launched = _browser(p)
        yield launched
        launched.close()


def _context(browser, app, preferences: dict | None):
    """A browser profile signed in as the owner (the session token in place, as after signing in)."""
    context = browser.new_context(viewport={"width": 1280, "height": 900}, locale="en-US")
    context.grant_permissions(["clipboard-read", "clipboard-write"], origin=app.base_url.rstrip("/"))
    context.add_init_script(f"""
      try {{
        if (!localStorage.getItem({json.dumps(TOKEN_KEY)})) localStorage.setItem({json.dumps(TOKEN_KEY)}, {json.dumps(app.token)});
        const seen = {json.dumps(preferences or {})};
        const stored = JSON.parse(localStorage.getItem({json.dumps(PREFERENCES_KEY)}) || "{{}}");
        localStorage.setItem({json.dumps(PREFERENCES_KEY)}, JSON.stringify({{ ...stored, ...seen }}));
      }} catch (_) {{}}
    """)
    return context


@pytest.fixture(scope="module")
def context(browser, app):
    app.install_chat_model()
    profile = _context(browser, app, SEEN)
    yield profile
    profile.close()


class Watch:
    """What a page logged: JavaScript errors, uncaught exceptions, failed GETs (4xx / 5xx) and any 5xx."""

    def __init__(self, page, origin: str):
        self.problems: list[str] = []
        page.on("console", lambda message: message.type == "error" and self.problems.append(f"console: {message.text}"))
        page.on("pageerror", lambda error: self.problems.append(f"page error: {error}"))

        def response(answer) -> None:
            if not answer.url.startswith(origin):
                return
            if answer.status >= 500 or (answer.status >= 400 and answer.request.method == "GET"):
                self.problems.append(f"HTTP {answer.status} {answer.request.method} {answer.url}")
        page.on("response", response)

    def assert_clean(self) -> None:
        assert not self.problems, "\n".join(self.problems)


def _open(context, app, hash_part: str = ""):
    page = context.new_page()
    watch = Watch(page, app.base_url.rstrip("/"))
    page.goto(app.base_url + hash_part)
    page.wait_for_selector("#account-area :text('@smoke.owner')", timeout=30000)
    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except playwright.TimeoutError:
        pass                                           # a poll in flight: the page is up anyway
    return page, watch


def _shot(page, shots: Path, name: str) -> None:
    page.screenshot(path=str(shots / f"{name}.png"))


def _open_settings(page):
    page.evaluate("() => document.getElementById('open-settings').click()")    # Sidebar > More > System > Settings
    page.wait_for_selector(f"{DIALOG} h3:text-is('Health')")


def _toast(page, text: str) -> None:
    page.wait_for_selector(f".toast:has-text({json.dumps(text)})")


# --------------------------------------------------------------------------- #
# First start
# --------------------------------------------------------------------------- #

def test_first_run_guide_with_no_chat_model(browser, app, shots):
    app.install_chat_model(False)                      # only bge-m3: no model to chat with
    assert app.api("GET", "/api/models") == []         # the embedding model is not offered for chatting
    profile = _context(browser, app, None)             # a browser that never saw the first start's dialogs
    try:
        page = profile.new_page()
        watch = Watch(page, app.base_url.rstrip("/"))
        asked = []                                     # STR-1: GitHub is asked for a llama.cpp build only on a click
        page.on("request", lambda request: "/api/llamacpp/update" in request.url and asked.append(request.url))
        page.goto(app.base_url)
        page.wait_for_selector(f"{DIALOG} h2:text-is('Welcome: choose your models')", timeout=30000)
        page.wait_for_selector(f"{DIALOG} h3:text-is('Proposed for this computer')", timeout=20000)
        hardware = app.api("GET", "/api/llamacpp/hardware")
        if hardware.get("needs_build"):                # no build here (the smoke's HOME is empty): the offer's button
            page.wait_for_selector(f"{DIALOG} section.llamacpp-first-build button:text-is('Get the official build')")
            assert page.locator(f"{DIALOG} section.llamacpp-first-build [role=status]").count() == 1
        else:
            assert page.locator(f"{DIALOG} section.llamacpp-first-build").count() == 0
        assert asked == []
        page.wait_for_selector(f"{DIALOG} h3:text-is('Catalogue')")
        assert page.locator(f"{DIALOG} code:has-text('ollama pull ')").count() >= 1      # commands to copy, no download
        assert page.locator(f"{DIALOG} table tbody tr").count() >= 3
        _shot(page, shots, "01_first_run_guide")
        page.locator(f"{DIALOG} code:has-text('ollama pull ')").first.locator("xpath=..").locator("button:text-is('Copy')").click()
        _toast(page, "Command copied")
        assert page.evaluate("() => navigator.clipboard.readText()").startswith("ollama pull ")
        app.fake.chat_installed = True                 # the user ran the command: Refresh reads the models again
        with page.expect_response(lambda answer: answer.url.endswith("/api/models/refresh")) as refreshed:
            page.click(f"{DIALOG} button:text-is('Refresh')")
        assert refreshed.value.ok
        # bge-m3 was "installed" before the Refresh too: the chat model's own card must say it now
        page.wait_for_selector(f"{DIALOG} div:has(> div > strong:text-is('Fast chat')) span:text-is('installed')")
        page.click(f"{DIALOG} .dialog-header button[aria-label='Close']")
        # the first start's next step once the guide is closed: the look of the app
        page.wait_for_selector(f"{DIALOG} h2:text-is('Make CarlEgid yours')", timeout=15000)
        _shot(page, shots, "02_first_start_appearance")
        page.click(f"{DIALOG} button:text-is('Not now')")
        page.wait_for_selector(DIALOG, state="detached")
        page.reload()                                  # the guide does not come back, a chat model is there now
        page.wait_for_selector("#account-area :text('@smoke.owner')", timeout=30000)
        page.wait_for_timeout(1500)
        assert page.locator(f"{DIALOG} h2:text-is('Welcome: choose your models')").count() == 0
        watch.assert_clean()
    finally:
        profile.close()


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #

def test_settings_health_and_model_guide(context, app, shots):
    page, watch = _open(context, app)
    _open_settings(page)
    page.click(f"{DIALOG} button:text-is('Run the checks')")
    summary = page.wait_for_selector(f"{DIALOG} p:has-text('no model was used')", timeout=60000)
    assert " ok, " in summary.inner_text() and page.locator(f"{DIALOG} h4:text-is('System')").count() == 1
    page.click(f"{DIALOG} button:text-is('Show the operations view')")
    for heading in ("Models loaded", "Users", "Jobs", "Backups", "Recent errors"):
        page.wait_for_selector(f"{DIALOG} h4:text-is({json.dumps(heading)})", timeout=20000)
    _shot(page, shots, "03_settings_health")
    page.click(f"{DIALOG} button:text-is('Model guide')")
    page.wait_for_selector(f"{TOP} h2:text-is('Model guide')")
    page.wait_for_selector(f"{TOP} h3:text-is('Proposed for this computer')", timeout=20000)
    page.select_option(f"{TOP} label:has-text('Purpose') select", "coding")     # the catalogue's filter
    assert page.locator(f"{TOP} table tbody tr").count() >= 1
    _shot(page, shots, "04_model_guide")
    page.keyboard.press("Escape")
    page.wait_for_selector(f"{DIALOG} h2:text-is('Model guide')", state="detached")
    assert page.locator(f"{DIALOG} h2:text-is('Settings')").count() == 1       # Esc closed the guide only
    watch.assert_clean()


def test_settings_client_configs_copy_and_test(context, app, shots):
    page, watch = _open(context, app)
    _open_settings(page)
    page.wait_for_selector(f"{DIALOG} button:text-is('Copy configuration')", state="attached", timeout=20000)
    clients = page.locator(f"{DIALOG} details summary strong").all_inner_texts()
    for name in ("Continue", "Cline", "Codex CLI", "Aider", "Zed (ACP)"):
        assert name in clients, clients
    continue_config = page.locator(f"{DIALOG} details:has(summary strong:text-is('Continue'))")
    continue_config.locator("summary").click()
    text = continue_config.locator("pre").inner_text()
    assert app.base_url.rstrip("/").rsplit(":", 1)[0] in text or "127.0.0.1" in text
    continue_config.locator("button:text-is('Copy configuration')").click()
    _toast(page, "Configuration copied")
    assert page.evaluate("() => navigator.clipboard.readText()") == text
    page.click(f"{DIALOG} button:text-is('Test connection')")
    result = page.wait_for_selector(f"{DIALOG} p:text-matches('^Connection (ok|failed)')", timeout=30000)
    assert result.inner_text().startswith("Connection ok"), result.inner_text()
    # STR-3: the real check of a client; Zed's (ACP) runs no model: the launcher the editor starts
    zed = page.locator(f"{DIALOG} details:has(summary strong:text-is('Zed (ACP)'))")
    zed.locator("summary").click()
    zed.locator("button:text-is('Check this client')").click()
    zed.locator("ol.check-list li").first.wait_for(timeout=30000)
    assert zed.locator("[role=status]").first.inner_text().strip(), "the verdict comes first"
    assert zed.locator("ol.check-list li").first.inner_text().count("The editor starts:") == 1
    assert zed.locator("summary .check-state").count() == 1        # the verdict also on the closed row
    page.wait_for_timeout(500)                                     # the verdict's fade-in, for the picture
    _shot(page, shots, "05_client_configs")
    watch.assert_clean()


def test_settings_api_keys_create_and_revoke(context, app, shots):
    page, watch = _open(context, app)
    _open_settings(page)
    page.wait_for_selector(f"{DIALOG} p:text-is('No API key yet.')")
    page.fill(f"{DIALOG} input[placeholder='Name (e.g. laptop, n8n)']", "smoke key")
    page.select_option(f"{DIALOG} label:has-text('Expiry') select", "30")
    page.click(f"{DIALOG} button:text-is('Create a key')")
    page.wait_for_selector(f"{DIALOG} p:has-text('The key is shown only now')")
    key = page.locator(f"{DIALOG} input[readonly][style*='monospace']").first.input_value()
    row = page.locator(f"{DIALOG} .memory-item:has-text('smoke key')")
    assert len(key) > 20 and row.count() == 1 and "expires" in row.inner_text()
    assert key[:6] in row.locator("code").inner_text()                     # only the prefix stays listed
    _shot(page, shots, "06_api_keys")
    row.locator("button:text-is('Revoke')").click()
    page.click(f"{TOP} button:text-is('Revoke')")                              # the confirmation
    page.wait_for_selector(f"{DIALOG} p:text-is('No API key yet.')")
    assert app.api("GET", "/api/api-keys")["keys"] == []
    watch.assert_clean()


def test_settings_webhooks_and_packages(context, app, shots):
    page, watch = _open(context, app)
    _open_settings(page)
    page.wait_for_selector(f"{DIALOG} p:has-text('Webhooks are turned off')")
    page.fill(f"{DIALOG} input[placeholder='Name (e.g. n8n)']", "smoke hook")
    page.fill(f"{DIALOG} input[placeholder='https://...']", "https://hooks.example.org/carlegid")
    page.click(f"{DIALOG} button:text-is('Add the webhook')")
    page.wait_for_selector(f"{DIALOG} p:has-text('The signing secret is shown only now')")
    hook = page.locator(f"{DIALOG} .memory-item:has-text('smoke hook')")
    assert hook.count() == 1 and "public addresses only" in hook.inner_text()
    _shot(page, shots, "07_webhooks")
    hook.locator("button:text-is('Remove')").click()
    page.wait_for_selector(f"{DIALOG} .memory-item:has-text('smoke hook')", state="detached")
    # Packages: the three dialogs open (nothing is downloaded: the catalog asks before browsing a repository)
    page.click(f"{DIALOG} button:text-is('Export a package')")
    page.wait_for_selector(f"{TOP} h2:text-is('Export a package')")
    assert page.locator(f"{TOP} input[placeholder='Package name']").input_value() == "my-carlegid"
    _shot(page, shots, "08_export_package")
    page.keyboard.press("Escape")
    page.click(f"{DIALOG} button:text-is('Package catalog')")
    page.wait_for_selector(f"{TOP} h2:text-is('Package catalog')")
    page.wait_for_selector(f"{TOP} button:text-is('Browse')")              # after the listed sources are read
    assert page.locator(f"{TOP} button:text-is('Install the selected items')").is_disabled()
    page.keyboard.press("Escape")
    page.click(f"{DIALOG} button:text-is('Import a package')")
    page.wait_for_selector(f"{TOP} h2:text-is('Import a package')")
    page.keyboard.press("Escape")
    watch.assert_clean()


# --------------------------------------------------------------------------- #
# Chat: share, project toolbox, Try N approaches
# --------------------------------------------------------------------------- #

def test_share_dialog(context, app, shots):
    chat = app.api("POST", "/api/conversations", {"title": "Smoke chat"})
    page, watch = _open(context, app, f"#/c/{chat['id']}")
    page.click("#chat-share")
    page.wait_for_selector(f"{DIALOG} h2:text-is('Share this chat')")
    page.wait_for_selector(f"{DIALOG} p:text-is('This chat is not shared.')")
    page.check(f"{DIALOG} label:has-text('Do not show the attachments') input")
    page.click(f"{DIALOG} button:text-is('Create the link')")
    link = page.wait_for_selector(f"{DIALOG} label:has-text('Link') input").input_value()
    assert link.startswith(app.base_url) and "#/s/" in link
    assert "without attachments" in page.locator(f"{DIALOG} p:has-text('opened 0 times')").inner_text()
    page.click(f"{DIALOG} button:text-is('Copy the link')")
    _toast(page, "Link copied")
    assert page.evaluate("() => navigator.clipboard.readText()") == link
    page.click(f"{DIALOG} summary:text-is('All my shared links')")
    page.wait_for_selector(f"{DIALOG} details .memory-item strong:text-is('Smoke chat')")
    _shot(page, shots, "09_share_dialog")
    page.click(f"{DIALOG} .dialog-footer button:text-is('Revoke the link')")
    page.wait_for_selector(f"{DIALOG} p:text-is('This chat is not shared.')")
    page.keyboard.press("Escape")
    watch.assert_clean()


def test_project_toolbox_saved_with_the_project(context, app, shots):
    page, watch = _open(context, app)
    page.evaluate("() => document.getElementById('nav-new-project').click()")    # Sidebar > Projects > +
    page.wait_for_selector(f"{DIALOG} h3:text-is('Permissions and tools')")
    page.wait_for_selector(f"{DIALOG} .toolbox-groups select[aria-label='python']")
    presets = page.eval_on_selector(f"{DIALOG} label:has-text('Permission preset') select", "s => [...s.options].map(o => o.value)")
    assert {"analysis_only", "sandboxed_coding", "coding_git", "personal_automation"} <= set(presets)
    page.fill(f"{DIALOG} label:has-text('Name') input", "Smoke project")
    page.select_option(f"{DIALOG} label:has-text('Permission preset') select", "sandboxed_coding")
    assert "tests offline" in page.inner_text(f"{DIALOG} .toolbox-preset-info")
    page.select_option(f"{DIALOG} .toolbox-groups select[aria-label='python']", "allow")
    page.select_option(f"{DIALOG} .toolbox-groups select[aria-label='email']", "deny")
    _shot(page, shots, "10_project_toolbox")
    page.click(f"{DIALOG} .dialog-footer button:text-is('Create')")
    page.wait_for_selector(f"{DIALOG} h3:text-is('Permissions and tools')", state="detached")
    project = next(item for item in app.api("GET", "/api/projects") if item["name"] == "Smoke project")
    toolbox = project["toolbox"] if isinstance(project["toolbox"], dict) else json.loads(project["toolbox"])
    assert project["tool_preset"] == "sandboxed_coding"
    assert toolbox == {"allow": ["python"], "deny": ["email"]}
    watch.assert_clean()


def test_try_n_approaches(context, app, shots):
    page, watch = _open(context, app)
    sent: list[dict] = []
    page.on("request", lambda request: sent.append(request.post_data_json)
            if request.method == "POST" and request.url.endswith("/api/chat") else None)
    page.click("button.plus-menu-button")
    arena = page.wait_for_selector(".composer-menu.plus-menu select.arena-select")
    assert arena.eval_on_selector_all("option", "options => options.map(o => o.textContent)") == [
        "One approach", "Try 2 approaches", "Try 3 approaches", "Try 4 approaches"]
    arena.select_option("2")
    assert "on" in arena.get_attribute("class").split()
    _shot(page, shots, "11_try_n_approaches")
    page.keyboard.press("Escape")
    page.fill("#composer textarea", "Two ways to say hello")
    page.keyboard.press("Enter")
    page.get_by_text("Fresh.", exact=True).first.wait_for(timeout=30000)       # the fake model's answer
    assert [body.get("arena_attempts") for body in sent] == [2]
    assert page.eval_on_selector("select.arena-select", "s => s.value") == "0"  # for one message only
    watch.assert_clean()


# --------------------------------------------------------------------------- #
# Documents
# --------------------------------------------------------------------------- #

def test_document_inspector_and_query_test(context, app, shots):
    folder = app.base / "Smoke documents"
    folder.mkdir(exist_ok=True)
    (folder / "pump note.md").write_text(NOTE, encoding="utf-8")
    page, watch = _open(context, app)
    page.evaluate("() => document.getElementById('open-documents').click()")   # Sidebar > More > General > Documents
    page.wait_for_selector(f"{DIALOG} h2:text-is('Documents')")
    page.fill(f"{DIALOG} input[aria-label='Folder path']", str(folder))
    page.click(f"{DIALOG} button:text-is('Add folder')")
    for _ in range(120):                               # indexed in the background (the fake model's embeddings)
        sources = [item for item in app.api("GET", "/api/knowledge/sources") if item.get("path") == str(folder)]
        if sources and sources[0].get("status") != "indexing" and sources[0].get("chunk_count"):
            break
        page.wait_for_timeout(250)
    else:
        pytest.fail(f"the folder was not indexed: {sources}")
    page.click(f"{DIALOG} .memory-item:has-text('Smoke documents') button:text-is('Files')")
    page.wait_for_selector(f"{TOP} h2:text-is('Import report')")
    page.click(f"{TOP} button:text-is('Inspect')")
    page.wait_for_selector(f"{TOP} h2:text-is('Document inspector')")
    chunk = page.wait_for_selector(f"{TOP} .inspector-chunk", timeout=15000)
    assert "garden pump" in chunk.inner_text()
    assert "extractor: markdown" in page.locator(f"{TOP} p:has-text('extractor:')").inner_text()
    _shot(page, shots, "12_document_inspector")
    page.keyboard.press("Escape")
    page.keyboard.press("Escape")
    page.wait_for_selector(f"{DIALOG} h2:text-is('Import report')", state="detached")
    page.fill(f"{DIALOG} input[aria-label='Query to test']", "garden pump seal")
    page.click(f"{DIALOG} .inspector-query button:text-is('Test')")
    hit = page.wait_for_selector(f"{DIALOG} .inspector-query .memory-item", timeout=20000)
    assert "pump note.md" in hit.inner_text() and "dense" in hit.inner_text()
    assert page.locator(f"{DIALOG} .inspector-rankings .inspector-ranking").count() >= 2
    _shot(page, shots, "13_query_test")
    watch.assert_clean()


# --------------------------------------------------------------------------- #
# Library and @name
# --------------------------------------------------------------------------- #

def _open_library(page, tab: str) -> None:
    page.fill("#composer textarea", "/library")                 # the "/" command
    page.wait_for_selector(".slash-menu:not([hidden]) .slash-item:has-text('/library')")
    page.keyboard.press("Enter")
    page.wait_for_selector(f"{DIALOG} h2:text-is('Library')")
    page.click(f"{DIALOG} button[aria-pressed]:text-is({json.dumps(tab)})")


def test_library_agents_and_at_name(context, app, shots):
    agent = app.base / "smoke-helper.md"
    agent.write_text(AGENT_FILE, encoding="utf-8")
    page, watch = _open(context, app)
    _open_library(page, "Agents")
    with page.expect_file_chooser() as chooser:
        page.click(f"{DIALOG} button:has-text('Import an agent file as an assistant')")
    chooser.value.set_files(str(agent))
    _toast(page, "Assistant created: smoke-helper")
    row = page.locator(f"{DIALOG} .memory-item:has(.memory-item-name:text-is('@smoke-helper'))")
    row.wait_for()
    assert "Tools: read_file" in row.inner_text()                  # the file's "Read" mapped to CarlEgid's tool
    with page.expect_download() as download:
        row.locator("button[title='Export as an agent file']").click()
    assert Path(download.value.path()).read_text(encoding="utf-8").startswith("---\nname: smoke-helper\n")
    _shot(page, shots, "14_library_agents")
    row.locator("button:text-is('Use')").click()
    page.wait_for_selector(f"{DIALOG} h2:text-is('Library')", state="detached")
    assert page.input_value("#composer textarea") == "@smoke-helper "
    # "@" in the box offers the custom agent; Enter writes it
    page.fill("#composer textarea", "")
    page.type("#composer textarea", "@smoke")
    option = page.wait_for_selector(".slash-menu:not([hidden]) .slash-item:has-text('@smoke-helper')")
    assert "answers the smoke test" in option.inner_text()
    _shot(page, shots, "15_at_name")
    page.keyboard.press("Enter")
    assert page.input_value("#composer textarea") == "@smoke-helper "
    watch.assert_clean()


def test_library_prompts_and_recipes(context, app, shots):
    page, watch = _open(context, app)
    _open_library(page, "Prompts")
    page.click(f"{DIALOG} button:has-text('New prompt')")
    page.wait_for_selector(f"{TOP} h2:text-is('New prompt')")
    page.fill(f"{TOP} label:has-text('Name') input", "bug-report")
    page.fill(f"{TOP} label:has-text('Title') input", "Bug report")
    page.fill(f"{TOP} label:has-text('Text') textarea", "Find the bug in {{file}} that causes {{symptom|a crash}}")
    page.click(f"{TOP} button:text-is('Save')")
    row = page.locator(f"{DIALOG} .memory-item:has(.memory-item-name:text-is('/bug-report'))")
    row.wait_for()
    assert "version 1" in row.text_content()
    _shot(page, shots, "16_library_prompts")
    row.locator("button:text-is('Use')").click()
    page.wait_for_selector(f"{TOP} h2:text-is('Bug report')")
    assert page.locator(f"{TOP} label.form-field").all_inner_texts() == ["file", "symptom"]
    page.click(f"{TOP} button:text-is('Insert')")                      # the required value is missing
    _toast(page, "Missing values: file")
    page.fill(f"{TOP} label:has-text('file') input", "calc.py")
    page.click(f"{TOP} button:text-is('Insert')")
    assert page.input_value("#composer textarea") == "Find the bug in calc.py that causes a crash"
    page.fill("#composer textarea", "")
    page.type("#composer textarea", "/bug")
    page.wait_for_selector(".slash-menu:not([hidden]) .slash-item:has-text('/bug-report')")
    page.keyboard.press("Escape")
    page.fill("#composer textarea", "")
    _open_library(page, "Recipes")
    page.fill(f"{DIALOG} textarea[placeholder='Paste a recipe (YAML) or open a file']", RECIPE)
    page.click(f"{DIALOG} button:text-is('Check')")
    page.wait_for_selector(f"{DIALOG} h3:text-is('Make report')")
    facts = page.locator(f"{DIALOG} ul li").all_inner_texts()
    assert any("developer" in fact for fact in facts) and "Check: grep -q hello report.md" in facts
    assert page.locator(f"{DIALOG} label:has-text('word') input").count() == 1
    assert page.locator(f"{DIALOG} button:text-is('Run in a new chat')").count() == 1
    _shot(page, shots, "17_library_recipes")
    watch.assert_clean()
