"""python -m engine.app.stop_chats: every running chat turn stopped from this computer (the owner, 25/11)."""

import io

from engine.app import stop_chats

CONFIG = {"server": {"engine_port": 8780, "lan_access": False}}


def test_it_asks_the_owner_route_and_names_the_stopped_chats():
    asked, out = [], io.StringIO()
    code = stop_chats.stop_all(CONFIG, out, post=lambda url: asked.append(url) or {"conversation_ids": ["a", "b"]})
    assert code == 0 and asked and asked[0].endswith("/api/chat-active/all/stop")
    assert out.getvalue().strip() == "Stopped 2 chat(s): a, b."


def test_nothing_running_and_an_engine_that_does_not_answer():
    out = io.StringIO()
    assert stop_chats.stop_all(CONFIG, out, post=lambda url: {"conversation_ids": []}) == 0
    assert out.getvalue().strip() == "No chat was running."
    out = io.StringIO()
    assert stop_chats.stop_all(CONFIG, out, post=lambda url: None) == stop_chats.UNREACHABLE
    assert "does not answer" in out.getvalue()
