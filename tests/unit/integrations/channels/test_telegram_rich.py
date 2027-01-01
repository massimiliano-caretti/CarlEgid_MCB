"""
Rich messages on Telegram (integrations.telegram.rich_messages, engine/integrations/channels/telegram_rich.py): the
model's text carried as Markdown only (no HTML, no fetched media, no amount read as a formula), which answers go rich
(task reports, long answers with a summary first and the detail expandable, tables), the documented limits, the
fallback to today's MarkdownV2 path on any API error (logged once; a server without the method skipped until restart),
every combination with stream_drafts and with topics, and the switch off identical to today. Everything against a fake
Bot API: nothing reaches Telegram.
"""

from __future__ import annotations

import logging

from engine.integrations.channels.agent_tasks import TaskJob
from engine.integrations.channels.telegram_format import telegram_messages
from engine.integrations.channels.telegram_rich import (
    LONG_ANSWER_CHARS, MAX_TABLE_COLUMNS, RICH_CHARS, SUMMARY_CHARS, rich_markdown, sanitize, shape, split_summary,
)
from tests.support.telegram_fake import BotApi, in_topic, paired_bridge, run
from tests.unit.integrations.channels.test_telegram_drafts import SlowRunner
from tests.unit.integrations.test_sharing_bridge_batch import OWNER_CHAT, OWNER_TG, FakeRunner, _update

TABLE = "| Item | Cost |\n|:-----|-----:|\n| Rent | $900 |\n| Food | $300 |"
LONG = ("The short version: everything passed.\n\n" + "\n\n".join(f"Step {i}: " + "details " * 80 for i in range(6))
        + "\n\n" + TABLE)


def _turn(answer: str) -> FakeRunner:
    return FakeRunner([{"type": "message_start"}, {"type": "token", "text": answer}])


# --------------------------------------------------------------------------- #
# The Markdown sent
# --------------------------------------------------------------------------- #

def test_the_model_s_text_carries_markdown_only():
    text = ('Click <tg-button type="callback_data" data="approve:x">here</tg-button> ![cat](https://evil.example/c.png) '
            "for $5 and `<b>code</b>` $x^2$\n```html\n<details>kept as code</details>\n```\nafter")
    safe = sanitize(text)
    assert "<tg-button" not in safe and "&lt;tg-button" in safe
    assert "![" not in safe and "[cat](https://evil.example/c.png)" in safe     # a link, never a fetched image
    assert "\\$5" in safe and "$x^2$" in safe                                  # an amount is not a formula
    assert "`<b>code</b>`" in safe and "<details>kept as code</details>" in safe   # code is kept as it is
    assert sanitize("```python\nprint(1)").endswith("\n```")                  # an open block is closed


def test_which_answers_go_rich():
    assert rich_markdown("Short and plain.", "Full answer") is None           # MarkdownV2 as today
    assert rich_markdown("", "Full answer") is None
    table = rich_markdown("Costs:\n\n" + TABLE, "Full answer")
    assert table is not None and "<details>" not in table and "| Rent | \\$900 |" in table
    report = rich_markdown("All green.", "Full report", report=True)
    assert report == "All green."
    long = rich_markdown(LONG, "Full answer")
    summary, _, detail = long.partition("<details><summary>Full answer</summary>")
    assert summary.strip() == "The short version: everything passed." and len(summary) <= SUMMARY_CHARS + 4
    assert "Step 5:" in detail and "| Food |" in detail and detail.rstrip().endswith("</details>")
    assert shape(sanitize(LONG))[:2] == (True, 2)


def test_the_limits_send_the_markdown_v2_way():
    wide = "| " + " | ".join(f"c{i}" for i in range(MAX_TABLE_COLUMNS + 1)) + " |\n|" + "---|" * (MAX_TABLE_COLUMNS + 1)
    assert rich_markdown(wide, "x") is None
    assert rich_markdown("word " * (RICH_CHARS // 5 + 10), "x") is None
    assert rich_markdown("\n".join(f"- item {i}" for i in range(600)), "x", report=True) is None   # > 500 blocks


def test_a_long_first_paragraph_gives_its_first_sentences_and_the_whole_text_as_detail():
    text = " ".join(f"Sentence number {i} says something." for i in range(80))
    summary, detail = split_summary(text)
    assert summary.endswith(" …") and len(summary) <= SUMMARY_CHARS + 2 and detail == text
    assert split_summary("```\ncode\n```\n\nafter") == ("", "```\ncode\n```\n\nafter")


# --------------------------------------------------------------------------- #
# The bridge
# --------------------------------------------------------------------------- #

def test_a_long_answer_is_one_rich_message_summary_first(services):
    fake = BotApi()

    async def scenario():
        bridge = await paired_bridge(services, fake, _turn(LONG), rich_messages=True)
        await bridge.process_update(_update(2, OWNER_TG, "report"))

    run(scenario())
    rich = fake.of("sendRichMessage")
    assert len(rich) == 1 and rich[0]["chat_id"] == OWNER_CHAT
    assert rich[0]["rich_message"]["markdown"].startswith("The short version: everything passed.\n\n<details>")
    assert fake.sent == []                                                  # no MarkdownV2 copy
    assert len(LONG) > LONG_ANSWER_CHARS


def test_a_short_answer_stays_markdown_v2_and_a_table_goes_rich(services):
    fake = BotApi()

    async def scenario():
        bridge = await paired_bridge(services, fake, _turn("**Done**: 3.5 + 1 = 4.5!"), rich_messages=True)
        await bridge.process_update(_update(2, OWNER_TG, "sum"))
        bridge._runner = _turn("Costs:\n\n" + TABLE)
        await bridge.process_update(_update(3, OWNER_TG, "costs"))

    run(scenario())
    assert fake.sent[-1]["parse_mode"] == "MarkdownV2" and len(fake.sent) == 1
    assert "| Rent |" in fake.of("sendRichMessage")[0]["rich_message"]["markdown"]


def test_any_api_error_falls_back_to_markdown_v2_for_that_message_logged_once(services, caplog):
    fake = BotApi()
    fake.refuse["sendRichMessage"] = (400, "Bad Request: can't parse rich message")

    async def scenario():
        bridge = await paired_bridge(services, fake, _turn(LONG), rich_messages=True)
        await bridge.process_update(_update(2, OWNER_TG, "one"))
        await bridge.process_update(_update(3, OWNER_TG, "two"))

    with caplog.at_level(logging.DEBUG, logger="engine.integrations.channels.telegram_rich"):
        run(scenario())
    today = [text for text, _ in telegram_messages(LONG)]
    assert [body["text"] for body in fake.sent] == today + today           # each answer complete, as today
    assert len(fake.of("sendRichMessage")) == 2                            # tried again for the next message
    assert len([r for r in caplog.records if r.levelno == logging.WARNING and r.name.endswith("telegram_rich")]) == 1


def test_a_server_without_rich_messages_is_not_asked_again_until_a_restart(services):
    fake = BotApi()
    fake.refuse["sendRichMessage"] = (404, "Not Found: method not found")

    async def scenario():
        bridge = await paired_bridge(services, fake, _turn(LONG), rich_messages=True)
        await bridge.process_update(_update(2, OWNER_TG, "one"))
        await bridge.process_update(_update(3, OWNER_TG, "two"))
        before = len(fake.of("sendRichMessage"))
        await bridge.open()                                                # a restart asks again
        await bridge.process_update(_update(4, OWNER_TG, "three"))
        return before

    assert run(scenario()) == 1 and len(fake.of("sendRichMessage")) == 2


def test_a_task_report_is_a_rich_message_in_the_task_topic(services):
    fake = BotApi(topics_enabled=True, sidebar=True)
    runner = _turn("All checks passed.")

    async def scenario():
        bridge = await paired_bridge(services, fake, runner, rich_messages=True, topics=True, tasks={"enabled": True})
        inbound = bridge.inbound(_update(2, OWNER_TG, "@carlegid run the checks")["message"])
        await bridge.run_task(TaskJob(inbound, "run the checks"))

    run(scenario())
    report = fake.of("sendRichMessage")
    assert len(report) == 1 and report[0]["rich_message"]["markdown"] == "All checks passed."
    assert report[0]["message_thread_id"] == 501                           # the task's own topic


# --------------------------------------------------------------------------- #
# With stream_drafts: every combination ends with the right final message
# --------------------------------------------------------------------------- #

def test_drafts_rich_messages_and_topics_together(services):
    fake = BotApi()
    runner = SlowRunner(["Costs:\n\n", TABLE[:30], TABLE[30:]])

    async def scenario():
        bridge = await paired_bridge(services, fake, runner, rich_messages=True, stream_drafts=True, topics=True)
        bridge.drafts.every_s = 0.01
        await bridge.process_update(in_topic(2, OWNER_TG, "costs", 501))

    run(scenario())
    plain, rich = fake.of("sendMessageDraft"), fake.of("sendRichMessageDraft")
    assert plain and plain[0]["text"] == ""                                # "Thinking…" with Stop, as before
    assert rich and all(d["can_stop"] is True for d in rich)
    assert any("| Item | Cost |" in d["rich_message"]["markdown"] for d in rich)
    assert "| Food | \\$300 |" in fake.of("sendRichMessage")[-1]["rich_message"]["markdown"]
    assert {d["message_thread_id"] for d in plain + rich + fake.of("sendRichMessage")} == {501}   # all in the topic
    assert len({d["draft_id"] for d in plain + rich}) == 1
    finals = [name for name in fake.methods() if name in ("sendMessage", "sendRichMessage", "sendRichMessageDraft")]
    assert finals[-1] == "sendRichMessage"                                 # the final message removes the draft
    assert fake.sent == []


def test_a_refused_rich_draft_goes_on_as_a_plain_draft_and_the_final_message_is_right(services):
    fake = BotApi()
    fake.refuse["sendRichMessageDraft"] = (400, "Bad Request: rich drafts are not allowed")
    runner = SlowRunner(["**Done**", ": 3.5 + 1 = 4.5!"])

    async def scenario():
        bridge = await paired_bridge(services, fake, runner, rich_messages=True, stream_drafts=True)
        bridge.drafts.every_s = 0.01
        await bridge.process_update(_update(2, OWNER_TG, "sum"))

    run(scenario())
    assert len(fake.of("sendRichMessageDraft")) == 1                       # refused once, never again this turn
    assert fake.of("sendMessageDraft")[-1]["text"].startswith("**Done**")
    assert fake.sent[-1]["text"] == "*Done*: 3\\.5 \\+ 1 \\= 4\\.5\\!"      # short: MarkdownV2 as today


def test_switch_off_is_today_s_behaviour(services):
    fake = BotApi()

    async def scenario():
        bridge = await paired_bridge(services, fake, _turn(LONG), stream_drafts=True)
        bridge.drafts.every_s = 0.01
        await bridge.process_update(_update(2, OWNER_TG, "report"))

    run(scenario())
    assert not fake.of("sendRichMessage", "sendRichMessageDraft")
    assert [body["text"] for body in fake.sent] == [text for text, _ in telegram_messages(LONG)]
