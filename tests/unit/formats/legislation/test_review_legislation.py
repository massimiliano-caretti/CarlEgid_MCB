"""
Review round 10, engine/formats/legislation: a paragraph that repeals ANOTHER provision is not itself "repealed", while
Normattiva's repeal notes still are; hostile nesting is read without a RecursionError.
"""

from __future__ import annotations

import pytest

from engine.formats.legislation import parse_legislation
from engine.formats.legislation.parse import ABROGATED

NIR = """<NIR xmlns="http://www.normeinrete.it/nir/2.2/"><Legge><intestazione><titoloDoc>Legge di prova</titoloDoc>
</intestazione><articolato>
<articolo id="art1"><num>Art. 1</num><comma id="art1-com1"><num>1.</num><corpo>L'articolo 3 della legge 10 gennaio
2000, n. 10, e' abrogato.</corpo></comma></articolo>
<articolo id="art2"><num>Art. 2</num><comma id="art2-com1"><num>1.</num><corpo>((ABROGATO))</corpo></comma></articolo>
</articolato></Legge></NIR>"""


def test_a_repealing_paragraph_is_in_force():
    doc = parse_legislation(NIR)
    assert doc.find_article("1").status == ""
    assert doc.find_article("1").children[0].status == ""
    assert doc.find_article("2").status == "repealed"


@pytest.mark.parametrize("text", ["((ABROGATO))", "((ARTICOLO ABROGATO DALLA L. 5 MAGGIO 2021, N. 40))", "Abrogato.",
                                  "[comma soppresso]", "Soppresso dal D.Lgs. 1/2020"])
def test_repeal_notes_are_recognised(text):
    assert ABROGATED.match(text)


@pytest.mark.parametrize("text", ["L'articolo 3 e' abrogato.", "Sono abrogate le seguenti disposizioni: a) ..."])
def test_repealing_text_is_not_a_repeal_note(text):
    assert not ABROGATED.match(text)


def test_hostile_nesting_does_not_overflow_the_stack():
    depth = 3000
    body = "<article><num>Art. 1</num>" + "<paragraph><num>1.</num>" * depth + "<content><p>deep</p></content>" \
        + "</paragraph>" * depth + "</article>"
    xml = (f'<akomaNtoso xmlns="http://docs.oasis-open.org/legaldocml/ns/akn/3.0"><act><body>{body}</body></act>'
           "</akomaNtoso>")
    doc = parse_legislation(xml)
    article = doc.articles()[0]
    assert "deep" in article.full_text()
