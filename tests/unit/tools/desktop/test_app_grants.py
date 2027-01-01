"""
Per-program authorisation of a chat's desktop session (engine/tools/desktop/app_grants.py): which steps ask, what the
card says, what an answer leaves behind. The session-level behaviour (one card per program, merged with a risky
step's card, never in guide / simulation, kept across the turns of a session) is in test_chat_desktop.py.
"""

from __future__ import annotations

from engine.tools.desktop import app_grants
from engine.tools.desktop.gate import DesktopAction, Target


def action(kind: str = "click", app: str = "Gedit") -> DesktopAction:
    return DesktopAction(kind=kind, target=Target(role="push button", name="Save", app=app))


def test_which_steps_ask():
    grants = app_grants.AppGrants()
    assert app_grants.needed(grants, action(), "direct") == "gedit"
    assert app_grants.needed(grants, action(), "background") == "gedit"
    assert app_grants.needed(None, action(), "direct") is None                  # ask_per_app off
    for mode in ("guide", "simulation"):                                         # nothing is sent: never asked
        assert app_grants.needed(grants, action(), mode) is None
    for kind in ("point", "wait", "read", "open_url", "open_folder", "open_file", "open_app"):
        assert app_grants.needed(grants, action(kind), "direct") is None
    assert app_grants.needed(grants, action(app=""), "direct") == ""             # unidentified: asked
    grants.answered("gedit", True, "ask")
    assert app_grants.needed(grants, action(app=" GEDIT "), "direct") is None


def test_what_an_answer_leaves():
    grants = app_grants.AppGrants()
    grants.answered("gedit", False, "ask")
    assert grants.denied == {"gedit"} and not grants.allowed
    grants.answered("mail", False, "confirm")                                    # a refused risky step: only it
    assert "mail" not in grants.denied
    grants.answered("", True, "ask")                                             # unidentified: never remembered
    assert grants.allowed == set() and grants.asked == 3
    grants.answered("gedit", True, "confirm")
    assert grants.allowed == {"gedit"} and not grants.denied


def test_the_cards_words():
    words = {"action": "click at (5, 6)", "effect": "sends", "risk": "send", "reasons": ("Send",)}
    assert app_grants.card_words(words, None, "confirm") is words
    merged = app_grants.card_words(words, "thunderbird", "confirm")
    assert merged["risk"] == "send" and "also allows CarlEgid on thunderbird" in merged["reasons"][-1]
    asked = app_grants.card_words(words, "", "ask")
    assert asked["risk"] == "app" and asked["action"].startswith("allow CarlEgid on an unidentified program")
    assert "click at (5, 6)" in asked["action"] and "until Desktop is turned off" in asked["effect"]
    assert app_grants.title(action(app="Gedit")) == "Allow CarlEgid on Gedit?"
