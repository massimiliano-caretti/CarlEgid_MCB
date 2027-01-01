"""
GRK-07, a skill from a demonstration in the browser pane: the owner's own actions in the pane while a workflow is
recorded become steps named by the element's role and accessible name, in time order among the chat's steps; every
typed text is a placeholder ({text_n}, {secret_n} for a secret field) and nothing typed is kept; a page keeps its
address without the query; the SKILL.md tells the agent to stop at a step whose element is missing.
"""

from __future__ import annotations

import asyncio

import pytest

from engine.integrations.browser import pane_actions
from engine.memory.workflow_recording import Recording, WorkflowRecorder, collect_steps, skill_markdown


def test_the_demonstration_becomes_named_steps_with_placeholders_in_time_order():
    messages = [{"role": "user", "content": "Scarica la fattura del mese", "created_at": "2026-12-15T10:00:01"}]
    browser = [
        {"action": "open", "url": "https://shop.example.org/login?next=/orders&session=abc", "at": "2026-12-15T10:00:02"},
        {"action": "click", "role": "text box", "name": "Email", "at": "2026-12-15T10:00:03"},
        {"action": "text", "role": "text box", "name": "Email", "chars": 18, "at": "2026-12-15T10:00:04"},
        {"action": "text", "role": "text box", "name": "Password", "secret": True, "chars": 9, "at": "2026-12-15T10:00:05"},
        {"action": "key", "key": "Enter", "at": "2026-12-15T10:00:06"},
        {"action": "click", "role": "link", "name": "Fatture", "at": "2026-12-15T10:00:07"},
        {"action": "click", "role": "", "name": "", "at": "2026-12-15T10:00:08"},
    ]
    requests, steps, holders = collect_steps(messages, "2026-12-15T10:00:00", None, None, browser)
    assert steps == [
        "Ask: Scarica la fattura del mese",
        "In the browser, open https://shop.example.org/login",
        "In the browser, click the text box «Email»",
        "In the browser, type {text_1} into the text box «Email»",
        "In the browser, type {secret_1} into the text box «Password»",
        "In the browser, press Enter",
        "In the browser, click the link «Fatture»",
        "In the browser, click (the recording could not name the element: check it)",
    ]
    text = skill_markdown("fattura", "Recorded workflow", steps, holders)
    assert "`{text_1}`: a value to type" in text and "`{secret_1}`: a secret to ask the user for" in text
    assert "stop at that step and say which element is missing" in text
    assert "abc" not in text and "session" not in text


def test_a_recording_takes_the_pane_actions_of_its_own_chat_only():
    class Services:
        workflow_recorder = WorkflowRecorder()

    services = Services()
    recording = services.workflow_recorder.start("chat-1", None)
    pane_actions._demonstrated(services, None, "chat-1", {"action": "click", "role": "button", "name": "Invia"})
    pane_actions._demonstrated(services, None, "chat-2", {"action": "click", "role": "button", "name": "Altro"})
    pane_actions._demonstrated(object(), None, "chat-1", {"action": "click"})       # no recorder yet: nothing
    assert [step["name"] for step in recording.browser_steps] == ["Invia"] and recording.browser_steps[0]["at"]
    assert isinstance(recording, Recording)


def test_the_pane_line_names_the_element_and_never_the_text():
    line = pane_actions.describe_input("text", {"text": "hunter2"}, {"role": "text box", "name": "Password",
                                                                      "secret": True})
    assert line == "the user typed 7 characters into «Password» (text box) (a secret field)" and "hunter2" not in line
    assert pane_actions.describe_input("click", {}, {"role": "button", "name": "Accedi"}) == \
        "the user clicked «Accedi» (button)"
    assert pane_actions.describe_input("click", {}, {}) == "the user clicked on the page"


def _browser():
    from engine.integrations.browser import detection
    return detection.detect_backend().ok


@pytest.mark.skipif(not _browser(), reason="no browser here")
def test_a_real_page_names_the_button_and_marks_the_password_field(tmp_path):
    from engine.integrations.browser.backend import LaunchOptions, launch_playwright

    (tmp_path / "index.html").write_text(
        "<title>Login</title><body style='margin:0'>"
        "<button style='position:absolute;left:0;top:0;width:200px;height:100px'>Accedi</button>"
        "<label>Parola d'ordine <input id=p type=password style='position:absolute;left:0;top:200px'></label>"
        "</body>")

    async def run():
        page = await launch_playwright(LaunchOptions())
        try:
            await page.goto((tmp_path / "index.html").as_uri())
            button = await page.describe_target("click", {"x": 0.01, "y": 0.01})
            await page.user_input("click", {"x": 0.01, "y": 0.01})
            await page.page.focus("#p")
            await page.page.keyboard.type("segreto")
            field = await page.describe_target("text", {"text": "x"})
            return button, field
        finally:
            await page.close()
    button, field = asyncio.run(asyncio.wait_for(run(), 90))
    assert button == {"role": "button", "name": "Accedi", "secret": False}
    assert field["secret"] is True and field["role"] == "text box" and "segreto" not in str(field)
