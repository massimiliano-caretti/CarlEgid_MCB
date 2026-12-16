"""Markdown of the artifact kinds: the blocks and inline marks, and untrusted text kept inert."""

from __future__ import annotations

import pytest

from engine.assistant.artifacts.kinds.markdown import render_inline, render_markdown, safe_url
from engine.assistant.artifacts.kinds.mathml import to_mathml
from engine.assistant.artifacts.kinds.theme import page

SAMPLE = """# Title *one*

Text with **bold**, *em*, ~~gone~~, ==marked==, `a<b>` and $x^2$.

| Name | Value |
|:-----|------:|
| a \\| b | **2** |

- one
- two
  - nested
- [x] done

3. three
4. four

```python
def f(x):
    return "s"  # note
```

$$
\\frac{a}{b} + \\sqrt{2}
$$

> quoted *text*

---

# Title one
"""


def test_blocks_render_as_valid_html(parse_html):
    html, headings = render_markdown(SAMPLE)
    parsed = parse_html(page("t", html))
    assert headings == [(1, "title-one", "Title one"), (1, "title-one-2", "Title one")]
    assert parsed.count("table") == 1 and parsed.count("th") == 2 and 'style="text-align:right"' in html
    assert "a | b" in html
    assert parsed.count("ul") == 2 and parsed.count("ol") == 1 and '<ol start="3">' in html
    assert '<input type="checkbox" disabled checked>' in html
    assert '<span class="tk-k">def</span>' in html and "tk-c" in html
    assert parsed.count("mfrac") == 1 and parsed.count("msqrt") == 1 and parsed.count("msup") == 1
    assert parsed.count("blockquote") == 1 and parsed.count("hr") == 1
    assert "<del>gone</del>" in html and "<mark>marked</mark>" in html and "<code>a&lt;b&gt;</code>" in html


@pytest.mark.parametrize("attack", [
    "<script>alert(1)</script>",
    "<img src=x onerror=alert(1)>",
    "[x](javascript:alert(1))",
    "[x]( jav\tascript:alert(1))",
    "![x](data:text/html;base64,PHNjcmlwdD4=)",
    '[x](https://ok "a\\" onmouseover=\\"alert(1))',
    "<svg onload=alert(1)>",
    "```\n</code></pre><script>alert(1)</script>\n```",
    "$</math><script>alert(1)</script>$",
    "| a |\n|---|\n| <script>x</script> |",
])
def test_untrusted_markdown_cannot_inject(parse_html, attack):
    html, _ = render_markdown(attack)
    parsed = parse_html(page("t", html))
    assert parsed.scripts == []
    assert parsed.count("svg") == 0 and parsed.count("script") == 0


def test_safe_urls():
    assert safe_url("https://a.b/c") == "https://a.b/c"
    assert safe_url("../a.png") == "../a.png" and safe_url("#part") == "#part"
    assert safe_url("JavaScript:alert(1)") is None and safe_url("vbscript:x") is None
    assert safe_url("data:image/png;base64,AAAA", image=True) == "data:image/png;base64,AAAA"
    assert safe_url("data:image/svg+xml;base64,AAAA", image=True) is None


def test_inline_links_and_breaks():
    html = render_inline('see [the *site*](https://x.y "T") and <https://a.b> or https://c.d/e.')
    assert '<a href="https://x.y" title="T" rel="noopener noreferrer">the <em>site</em></a>' in html
    assert html.count("<a ") == 3 and html.endswith("</a>.")
    assert render_inline("a  \nb") == "a<br>\nb"
    assert render_inline(r"\*not em\*") == "*not em*"


def test_math_falls_back_to_plain_source():
    assert to_mathml("\\unknown{x}").startswith('<span class="math math-plain" data-tex="\\unknown{x}"><code>\\unknown{x}</code>')
    assert "<mi>α</mi>" in to_mathml("\\alpha")
    assert to_mathml("a_1^2").count("msubsup") == 2


def test_footnotes_contents_and_page_breaks():
    html, headings = render_markdown("# T\n\n[TOC]\n\n## A\n\nx[^n] and `[^n]` y[^gone]\n\n\\pagebreak\n\n### B\n\n"
                                     "```\n[^n]: in code\n```\n\n[^n]: The **note**.\n[^spare]: Never cited.\n")
    assert '<sup class="fn-ref" data-fn="n"><a href="#fn-n" id="fnref-n">1</a></sup>' in html
    assert "<code>[^n]</code>" in html and "y[^gone]" in html and "[^n]: in code" in html
    assert '<li id="fn-n" data-fn="n">The <strong>note</strong>. <a href="#fnref-n" class="fn-back">' in html
    assert '<li data-fn="spare" data-unused>Never cited.</li>' in html
    assert html.index("<section class=\"footnotes\"") > html.index("<h3")
    toc = html[html.index("<nav"):html.index("</nav>")]
    assert '<li class="toc-2"><a href="#a">A</a></li><li class="toc-3"><a href="#b">B</a></li>' in toc
    assert 'href="#t"' not in toc                                    # the one title stays out
    assert 'class="page-break" data-pagebreak' in html and [h[0] for h in headings] == [1, 2, 3]
    plain, _ = render_markdown("a [^1] \\\\pagebreak\n\n\\[TOC]\n")
    assert "[^1]" in plain and "<nav" not in plain and "page-break" not in plain
