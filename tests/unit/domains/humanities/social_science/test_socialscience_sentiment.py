"""
social_sentiment (the owner, 2026-11-07): the lexicon method (Sentix + VADER-like rules, computed by code), the
model's annotations (a structured answer, never a statistic) and their agreement with human labels (accuracy,
macro-F1, per-class P/R/F1, confusion, Cohen's kappa).
"""

from __future__ import annotations

import asyncio
import gzip
import json

import pytest

from engine.domains.humanities.social_science import sentiment as s

LEXICON = s.Lexicon({"bello": 0.75, "brutto": -0.75, "felice": 0.6, "odiare": -0.8, "pessimo": -0.9, "ottimo": 0.9})


def test_the_lexicon_rules_negation_intensifier_contrast_emoji_and_endings():
    assert s.lexicon_score("Un film bello", LEXICON)["label"] == "positive"
    assert s.lexicon_score("Un film non bello", LEXICON)["label"] == "negative"           # the negation flips
    plain = s.lexicon_score("bello", LEXICON)["polarity"]
    assert s.lexicon_score("molto bello", LEXICON)["polarity"] > plain                    # the intensifier
    assert s.lexicon_score("bello!!!", LEXICON)["polarity"] > plain                        # the exclamations
    mixed = s.lexicon_score("Bello il posto ma pessimo il servizio", LEXICON)
    assert mixed["label"] == "negative"                                                   # after "ma" weighs more
    assert s.lexicon_score("che giornata 😢", LEXICON)["label"] == "negative"
    assert s.lexicon_score("ragazze felici", LEXICON)["label"] == "positive"              # felici -> felice
    assert s.lexicon_score("odiato", LEXICON)["label"] == "negative"                      # odiato -> odiare
    assert s.lexicon_score("il treno parte alle otto", LEXICON) == {"polarity": 0.0, "label": "neutral",
                                                                    "words": [], "coverage": 0.0}


def test_the_model_annotates_in_batches_and_a_failed_call_is_never_guessed():
    calls = []

    async def ask(messages, schema, temperature=0.0):
        calls.append(messages)
        if len(calls) == 2:
            raise RuntimeError("timeout")
        count = messages[1]["content"].count("\n") + 1
        return {"items": [{"i": i + 1, "label": "positive", "polarity": 2.0, "irony": False, "confidence": 0.9,
                           "emotions": {"joy": 0.8}} for i in range(count)]}

    found = asyncio.run(s.model_annotations([f"testo {n}" for n in range(15)], ask, batch=10))
    assert len(found) == 15 and found[0]["label"] == "positive" and found[0]["polarity"] == 1.0   # clipped
    assert found[0]["emotions"]["joy"] == 0.8 and found[0]["emotions"]["anger"] == 0.0
    assert all("failed" in item for item in found[10:]) and "timeout" in found[10]["failed"]


def test_agreement_is_computed_by_code():
    gold = ["positive", "negative", "neutral", "positive"]
    found = s.agreement(gold, ["positive", "negative", "positive", ""])
    assert found["n"] == 3 and found["unanswered"] == 1
    assert found["accuracy"] == pytest.approx(2 / 3, abs=1e-4)
    assert found["per_class"]["positive"]["precision"] == 0.5 and found["per_class"]["neutral"]["recall"] == 0.0
    perfect = s.agreement(gold, gold)
    assert perfect["cohen_kappa"] == 1.0 and perfect["macro_f1"] == 1.0


def test_labelled_files_with_codes(tmp_path):
    path = tmp_path / "set.jsonl.gz"
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        for text, label in (("bello", "2"), ("brutto", "0"), ("boh", "1"), ("x", "9")):
            handle.write(json.dumps({"text": text, "label": label}) + "\n")
    rows = s.read_labelled(path, label_map={"0": "negative", "1": "neutral", "2": "positive"})
    assert rows == [("bello", "positive"), ("brutto", "negative"), ("boh", "neutral")]


def test_the_tool_reports_status_analyses_and_evaluates(tmp_path, services):
    from engine.domains.humanities.social_science.tools.sentiment import SocialSentimentTool
    from engine.tools.framework.base import ToolContext

    folder = s.resource_dir(services.settings.paths.data_dir)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / s.LEXICON_FILE).write_text("lemma,score,polarity,poly\nbello,0.75,Positive,0\nbrutto,-0.75,Negative,0\n",
                                         encoding="utf-8")

    async def emit(event):
        return None

    context = ToolContext(conversation_id="c1", model_name="m", services=services, emit=emit)
    tool = SocialSentimentTool()
    status = json.loads(asyncio.run(tool.run({"action": "status"}, context)).output)
    assert status["lexicon_installed"] is True
    found = json.loads(asyncio.run(tool.run({"action": "analyze", "method": "lexicon",
                                             "texts": ["un posto bello", "un posto brutto"]}, context)).output)
    assert [item["lexicon"]["label"] for item in found["items"]] == ["positive", "negative"]
    labelled = tmp_path / "gold.csv"
    labelled.write_text("text,label\nun posto bello,positive\nun posto brutto,negative\n", encoding="utf-8")
    scored = json.loads(asyncio.run(tool.run({"action": "evaluate", "method": "lexicon", "path": str(labelled)},
                                             context)).output)
    assert scored["lexicon"]["accuracy"] == 1.0


def test_retrieved_examples_and_self_consistency_help_the_model():
    pool = [("che bella giornata", "positive"), ("che schifo di servizio", "negative"), ("il treno parte", "neutral")]
    vectors = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]

    async def embed(texts):
        return [[1.0, 0.1, 0.0] if "bell" in text else [0.0, 1.0, 0.1] for text in texts]

    near = asyncio.run(s.nearest(["una bella serata", "servizio pessimo"], pool, vectors, embed, k=1))
    assert near == [[("che bella giornata", "positive")], [("che schifo di servizio", "negative")]]
    seen, labels = [], iter(["positive", "positive", "negative"])

    async def ask(messages, schema, temperature=0.0):
        seen.append((messages[1]["content"], temperature))
        return {"items": [{"i": 1, "label": next(labels), "polarity": 0.5, "irony": False, "confidence": 0.8,
                           "aspects": [{"target": "serata", "label": "positive"}]}]}

    async def examples(texts):
        return [[("che bella giornata", "positive")]]

    found = asyncio.run(s.model_annotations(["una bella serata"], ask, examples=examples, samples=3))
    assert "Labelled examples" in seen[0][0] and "-> positive" in seen[0][0] and seen[0][1] > 0
    assert found[0]["label"] == "positive" and found[0]["agreement"] == round(2 / 3, 3) and found[0]["readings"] == 3
    assert found[0]["aspects"] == [{"target": "serata", "label": "positive"}]
