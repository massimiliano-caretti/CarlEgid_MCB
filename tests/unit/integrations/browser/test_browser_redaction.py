"""A password or card number typed by the browser agent is masked in the stream, trace, audit log and stored history."""

from types import SimpleNamespace

from engine.integrations.browser.backend import Element, PageSnapshot
from engine.tools.web.browser import SECRET_MASK, BrowserTool


def context_with(page):
    session = SimpleNamespace(snapshot=page)
    manager = SimpleNamespace(peek=lambda conversation_id: session)
    return SimpleNamespace(services=SimpleNamespace(browsers=manager), conversation_id="c1")


PAGE = PageSnapshot(url="https://shop.example/login", elements=[
    Element(ref="e1", tag="input", type="email", name="Email"),
    Element(ref="e2", tag="input", type="password", name="Password"),
])


def test_password_field_value_is_masked():
    tool = BrowserTool()
    masked = tool.redact_arguments({"action": "type", "ref": "e2", "text": "hunter2"}, context_with(PAGE))
    assert masked == {"action": "type", "ref": "e2", "text": SECRET_MASK}


def test_card_number_is_masked_in_any_field_and_plain_text_is_not():
    tool = BrowserTool()
    card = tool.redact_arguments({"action": "type", "ref": "e1", "text": "4111 1111 1111 1111"}, context_with(PAGE))
    assert card["text"] == SECRET_MASK
    assert tool.redact_arguments({"action": "type", "ref": "e1", "text": "max@example.org"}, context_with(PAGE)) is None
    assert tool.redact_arguments({"action": "click", "ref": "e2"}, context_with(PAGE)) is None


def test_loop_public_arguments_mask_and_survive_a_broken_hook():
    from engine.agents.loop.tools import ToolExecutionMixin

    loop = ToolExecutionMixin.__new__(ToolExecutionMixin)
    loop._tools, loop._hidden_tools, loop._ctx = {"browser": BrowserTool()}, {}, context_with(PAGE)
    call = {"id": "1", "name": "browser", "arguments": {"action": "type", "ref": "e2", "text": "hunter2"}}
    assert loop._public_arguments(call)["text"] == SECRET_MASK
    assert call["arguments"]["text"] == "hunter2"                   # the model keeps the real value in this turn

    class Broken(BrowserTool):
        def redact_arguments(self, arguments, context):
            raise RuntimeError("boom")

    loop._tools = {"browser": Broken()}
    assert set(loop._public_arguments(call).values()) == {"••••••"}
    assert loop._public_arguments({"id": "2", "name": "other", "arguments": {"a": 1}}) == {"a": 1}
