"""Review round 10: static checks of the JetBrains plugin fixes (Kotlin cannot be compiled in the test environment)."""

from __future__ import annotations

import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
KOTLIN = ROOT / "integrations" / "jetbrains-carlegid" / "src" / "main" / "kotlin" / "dev" / "carlegid" / "jetbrains"


def _source(relative: str) -> str:
    return (KOTLIN / relative).read_text(encoding="utf-8")


def test_only_the_latest_review_refresh_is_shown():
    source = _source("review/ReviewService.kt")
    assert "val seq = refreshSeq.incrementAndGet()" in source
    assert "if (seq != refreshSeq.get()) return@background" in source
    assert "import java.util.concurrent.atomic.AtomicInteger" in source
    # a malformed answer keeps what is shown instead of killing the background task
    assert re.search(r"catch \(failure: EngineError\) \{.*?\} catch \(failure: RuntimeException\) \{", source, re.S)


def test_review_my_diff_reads_fields_without_throwing_on_json_null():
    source = _source("review/ReviewDiffService.kt")
    # JsonNull.asString / asBoolean throw: every field is read through a primitive check
    assert not re.search(r'get\("[a-z_]+"\)\?\.as(String|Boolean)', source)
    assert 'private fun JsonObject.text(name: String): String? = get(name)?.takeIf { it.isJsonPrimitive }?.asString' in source


def test_swing_chat_markdown_regexes_are_compiled_once():
    source = _source("toolwindow/SwingChatPanel.kt")
    body = source[source.index("fun markdown(source: String)"):]
    body = body[:body.index("\n        }\n")]
    assert "Regex(" not in body
    assert 'private val INLINE_CODE = Regex("`([^`]+)`")' in source


def test_run_page_without_a_run_id_says_there_is_no_turn():
    source = _source("actions/RunPage.kt")
    assert 'last.get("id").asString' not in source
    assert 'val lastId = last?.s("id").orEmpty()' in source


def test_test_connection_uses_the_values_typed_in_the_dialog():
    source = _source("settings/CarlEgidConfigurable.kt")
    test = source[source.index("private fun testConnection()"):]
    assert "urlField?.text" in test and "tokenField?.password" in test
    assert "EngineClient({ url }," in test
    assert "urlField = textField().bindText(settings::engineUrl)" in source
