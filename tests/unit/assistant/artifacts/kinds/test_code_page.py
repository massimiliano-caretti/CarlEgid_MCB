"""The code page driven with a real click: its button speaks the page's language (Copy, Copied or Selected and the
tooltip), and its highlighted tokens and line numbers reach WCAG AA on the code background in both themes."""

from __future__ import annotations

import pytest

from tests.unit.assistant.artifacts.kinds.page_driver import opened

SNIPPET = '# a comment\ndef area(r):\n    """The area."""\n    return 3.14159 * r ** 2  # pi r squared\n'
CONTRAST = r"""() => {
  function rgb(text) { const n = text.match(/[\d.]+/g).map(Number); return text.startsWith("color(") ? n.slice(0, 3).map((v) => v * 255) : n.slice(0, 3); }
  function lum(c) { const [r, g, b] = c.map((v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }); return 0.2126 * r + 0.7152 * g + 0.0722 * b; }
  const back = lum(rgb(getComputedStyle(document.querySelector("pre.lines")).backgroundColor));
  const ratio = (color) => { const a = lum(rgb(color)); return (Math.max(a, back) + 0.05) / (Math.min(a, back) + 0.05); };
  const out = {};
  document.querySelectorAll("pre.lines [class^=tk-]").forEach((n) => { out[n.className] = Math.min(out[n.className] || 99, ratio(getComputedStyle(n).color)); });
  out.number = ratio(getComputedStyle(document.querySelector("pre.lines .line"), "::before").color);
  return out;
}"""


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_the_button_is_translated_and_the_tokens_are_readable(tmp_path, scheme):
    with opened(tmp_path, "code", {"snippet.py": SNIPPET}, "Area", locale="it-IT", color_scheme=scheme,
                permissions=["clipboard-read", "clipboard-write"]) as (page, errors):
        button = page.locator("[data-action=copy]")
        button.wait_for(timeout=20000)
        assert button.inner_text() == "Copia" and button.get_attribute("title") == "Copia il codice"
        ratios = page.evaluate(CONTRAST)
        if len(ratios) > 1:                                                   # Pygments installed: the tokens too
            assert min(ratios.values()) >= 4.5, ratios
        assert ratios["number"] >= 4.5
        button.click()
        page.wait_for_function("document.querySelector('[data-action=copy]').textContent !== 'Copia'")
        assert button.inner_text() in ("Copiato", "Selezionata")
        assert errors == []
