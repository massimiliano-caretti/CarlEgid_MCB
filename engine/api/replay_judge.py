"""
The model's judgement of a replay's two answers (SG-4), only where code cannot decide (compare.needs_judge): the
Arena's pairwise judge on text that the evaluation gate already uses (gate_samples: its prompt, options and vote
parser), asked in both orders against the position bias, on the replay's own model (the same model, as the owner
asks). A verdict only when both orders agree: before -> worse, after -> better, a tie -> same; disagreeing or
unreadable votes -> no verdict (the dimension stays "not comparable"). The answer is marked "by model" on the card.
"""

from __future__ import annotations

import logging

from engine.core.service_views import ModelAccess

logger = logging.getLogger(__name__)

BEFORE, AFTER = "before", "after"


def verdict_of(first_order: str | None, second_order: str | None) -> str | None:
    """better | worse | same from the two votes ("A" | "B" | "TIE"): A is `before` in the first order, `after` in the
    second; None when a vote is missing or the two disagree."""
    if first_order is None or second_order is None:
        return None
    first = {"A": BEFORE, "B": AFTER, "TIE": "tie"}[first_order]
    second = {"A": AFTER, "B": BEFORE, "TIE": "tie"}[second_order]
    if first != second:
        return None
    return {"tie": "same", AFTER: "better", BEFORE: "worse"}[first]


def make_judge(services: ModelAccess):
    """The judge a replay calls: (model, request, answer before, answer after) -> {"verdict" (None: no agreement),
    "model", "reason", "votes"}, or None when the model could not be asked."""

    async def judge(model: str | None, request: str, before: str, after: str) -> dict | None:
        from engine.domains.science.mlresearch.training import gate_samples as samples

        if not model:
            return None
        sample = {"messages": [{"role": "user", "content": request}], "reference": ""}
        votes = []
        for first, second in ((before, after), (after, before)):
            try:
                reply = await services.ollama.chat(model, samples.judge_messages(sample, first, second), think=False,
                                                   options=dict(samples.JUDGE_OPTIONS))
                vote, reason = samples.parse_vote(str((reply or {}).get("content") or ""))
            except Exception as exc:                  # no judgement: the answer stays "not comparable"
                logger.info("Replay judge not available: %s", exc)
                return None
            votes.append({"vote": vote, "reason": reason})
        verdict = verdict_of(votes[0]["vote"], votes[1]["vote"])
        return {"verdict": verdict, "model": model, "votes": votes, "reason": votes[0]["reason"] if verdict else ""}

    return judge
