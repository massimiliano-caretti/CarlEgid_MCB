"""The form page driven with real typing: a number field that does not read as a number says so under the field
(visible on a phone, tied to the field for a screen reader, readable in both themes) and the note goes when it is
fixed."""

from __future__ import annotations

import pytest

from tests.unit.assistant.artifacts.kinds.page_driver import opened
from tests.unit.assistant.artifacts.kinds.test_form import SOURCE

CONTRAST = r"""(node) => {
  function rgb(text) { const n = text.match(/[\d.]+/g).map(Number); return text.startsWith("color(") ? n.slice(0, 3).map((v) => v * 255) : n.slice(0, 3); }
  function lum(c) { const [r, g, b] = c.map((v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }); return 0.2126 * r + 0.7152 * g + 0.0722 * b; }
  let back = node; while (back && getComputedStyle(back).backgroundColor.endsWith(", 0)")) back = back.parentElement;
  const a = lum(rgb(getComputedStyle(node).color)), b = lum(rgb(getComputedStyle(back || document.body).backgroundColor));
  return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
}"""


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_not_a_number_is_said_under_the_field(tmp_path, scheme):
    with opened(tmp_path, "form", {"form.md": SOURCE}, "Tips", width=390, height=800, has_touch=True, is_mobile=True,
                color_scheme=scheme, locale="it-IT") as (page, errors):
        bill = page.locator("#f-bill")
        bill.wait_for(timeout=20000)
        bill.tap()
        bill.fill("")
        page.keyboard.type("84 euro abc")
        note = page.locator("#e-bill")
        assert note.is_visible() and note.inner_text() == "Non è un numero"
        assert "e-bill" in bill.get_attribute("aria-describedby").split() and bill.get_attribute("aria-invalid") == "true"
        assert note.evaluate(CONTRAST) >= 4.5
        bill.fill("")
        page.keyboard.type("90")
        assert page.locator("#e-bill").count() == 0 and bill.get_attribute("aria-invalid") is None
        assert errors == []
