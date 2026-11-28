"""The presence tools' input schemas under strict argument validation."""

from __future__ import annotations

import pytest

from engine.domains.everyday.presence.tools import AGENT_TOOLS, PresenceDiaryTool, PresenceUnderstandTool
from engine.tools.framework.arguments import tool_argument_check


@pytest.mark.parametrize("tool, arguments", [
    *[(factory(), {}) for factory in AGENT_TOOLS if factory.name not in ("presence_understand", "presence_voice_tone")],
    (PresenceDiaryTool(), {"action": "Recall", "day": "ieri", "part": "stamattina", "query": "Marco"}),
    (PresenceUnderstandTool(), {"text": "anzi no, domani", "known": "the meeting is at 10"}),
])
def test_calls_models_make_still_validate(tool, arguments):
    assert tool_argument_check(tool, arguments, strict=True).violations == []


def test_every_presence_tool_declares_offline_annotations():
    for factory in AGENT_TOOLS:
        assert factory().definition().annotations.open_world_hint is False
