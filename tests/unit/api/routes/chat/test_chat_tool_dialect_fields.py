"""
The chat request's own tool dialect (ChatBody.tool_dialect / tool_dialect_standard_only, the harness A/B's arms):
only the known values, carried into the turn request, absent = None (the setting decides), and only the owner on
this computer may set them.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from engine.agents.chat.request import ChatTurnRequest
from engine.api.routes.chat.chat import ChatBody


def test_known_values_only_and_none_by_default():
    assert ChatBody(message="x").tool_dialect is None and ChatBody(message="x").tool_dialect_standard_only is None
    for value in ("carlegid", "pi", "opencode", "auto"):
        assert ChatBody(message="x", tool_dialect=value).tool_dialect == value
    with pytest.raises(ValidationError):
        ChatBody(message="x", tool_dialect="hermes")


def test_the_fields_reach_the_turn_request():
    fields = ChatBody(message="x", tool_dialect="pi", tool_dialect_standard_only=True).model_dump()
    request = ChatTurnRequest(**fields, user_id=None)
    assert (request.tool_dialect, request.tool_dialect_standard_only) == ("pi", True)
    plain = ChatTurnRequest(**ChatBody(message="x").model_dump(), user_id=None)
    assert (plain.tool_dialect, plain.tool_dialect_standard_only) == (None, None)


def test_only_the_owner_on_this_computer_may_choose(isolated_settings):
    from engine.api.dependencies import get_access
    from engine.main import create_app
    from engine.security.auth.access_policy import Access

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        for access in (Access(user={"id": "u2", "role": "user"}, local=True), Access(user=None, local=False)):
            client.app.dependency_overrides[get_access] = lambda access=access: access
            answer = client.post("/api/chat", json={"message": "hi", "tool_dialect": "pi"})
            assert answer.status_code == 403, answer.text
        assert client.post("/api/chat", json={"message": "hi", "tool_dialect": "nope"}).status_code == 422
