"""
A scripted model for Argus's tests: it answers each pass by the step named in the prompt, with quotes taken from the
fenced text (so the verbatim gate has something real to verify), plus whatever a test wants to inject (an invented
quote, a sceptic rejection). No model, no network.
"""

from __future__ import annotations

import json
import re

FENCE = re.compile(r"<<<TEXT (\w+)>>>\n(.*?)\n<<<END \1>>>", re.DOTALL)


def fenced(user: str) -> str:
    match = FENCE.search(user)
    return match.group(2) if match else ""


class Script:
    """answer(kind, system, user, schema) for StubGateway; `seen` keeps (kind, user) of every call."""

    def __init__(self, quote_words: int = 8, invented: str = "", sceptic: str = "keep", technique: str = "loaded_language",
                 arguments: list[dict] | None = None):
        self.quote_words, self.invented, self.sceptic, self.technique = quote_words, invented, sceptic, technique
        self.arguments = arguments or []          # the argument pass's answer (argus.argument_pass)
        self.seen: list[tuple[str, str]] = []

    def _quote(self, text: str) -> str:
        words = text.split()
        return " ".join(words[:self.quote_words])

    def __call__(self, kind: str, system: str, user: str, schema: dict) -> dict | None:
        self.seen.append((kind, user))
        text = fenced(user)
        if kind == "reading":
            return {"digest": "A neutral summary.", "claims": ["a claim"], "actors": ["someone"]}
        if kind == "extract":
            spans = [{"quote": self._quote(text), "cue": "charged words", "family": "propaganda"}]
            if self.invented:
                spans.append({"quote": self.invented, "cue": "made up", "family": "propaganda"})
            return {"spans": spans}
        if kind == "classify":
            count = user.count("\n", user.index("CANDIDATES"), user.index("CONTEXT")) - 2
            return {"findings": [{"span": i, "technique": self.technique, "confidence": 0.8, "legitimacy": "manipulative",
                                  "reasoning": "it charges the reader"} for i in range(1, max(1, count) + 1)]}
        if kind == "fast":
            return {"digest": "A neutral summary.", "findings": [{"quote": self._quote(text), "technique": self.technique,
                                                                 "confidence": 0.7, "legitimacy": "manipulative",
                                                                 "reasoning": "charged"}]}
        if kind == "argument":
            return {"arguments": list(self.arguments)}
        if kind == "sceptic":
            count = len(re.findall(r"^\d+\. ", user.split("FINDINGS", 1)[1].split("SOURCE", 1)[0], re.MULTILINE))
            return {"reviews": [{"finding": i, "verdict": self.sceptic, "confidence": 0.6,
                                 "benign_reading": "it may be ordinary emphasis", "reason": "r"}
                                for i in range(1, count + 1)]}
        if kind == "synthesis":
            first = self._quote(text)
            return {"summary": "The text pushes one view.", "persuasion_vs_manipulation": "Mostly manipulative.",
                    "framing": {"problem_definition": "p", "causal_interpretation": "c", "moral_evaluation": "m",
                                "treatment": "t", "frames": ["conflict"], "episodic_or_thematic": "episodic",
                                "moral_foundations": ["care"], "salience": "s", "foregrounded": "f",
                                "made_invisible": "i", "quotes": [first, "a sentence that is not in the text at all"]},
                    "discourse": {"text": "t", "discursive_practice": "d", "social_practice": "s",
                                  "agency": [{"actor": "they", "role": "agent", "quote": first}],
                                  "identity_groups": ["us"], "implicit_ideology": "i"},
                    "narrative": {"heroes": [{"actor": "we", "quote": first}],
                                  "villains": [{"actor": "them", "quote": "invented villain words"}], "victims": [],
                                  "arc": "decline", "moral": "act"},
                    "omissions": [{"kind": "perspective", "hypothesis": "the other side is absent",
                                   "question": "what would they say?"}],
                    "sections": [{"section": 1, "assessment": "charged opening"}],
                    "recommendations": ["read slowly"], "inoculation": [{"technique": "loaded_language", "tip": "rewrite"}],
                    "limitations": ["short text"]}
        if kind == "compare":
            return {"overview": "o", "sources": [{"source": 1, "frame": "f", "emphasises": "e", "omits": "o", "tone": "t"}],
                    "shared_facts": ["x"], "disputed_points": ["y"], "reader_advice": ["z"]}
        if kind == "opposite":
            return {"opposite_frame": "f", "steelman": "s", "claims_to_check": ["c"], "what_the_source_leaves_out": ["w"]}
        return None


class FakeOllama:
    """services.ollama for the tool tests: chat() answers through a Script by the pass the prompt names."""

    KINDS = (("STEP 1 - NEUTRAL READING", "reading"), ("PASS 1 - EXTRACTION", "extract"),
             ("PASS 2 - CLASSIFICATION", "classify"), ("ANALYSIS (fast)", "fast"), ("PASS 3 - SCEPTIC", "sceptic"),
             ("STEPS 3-6", "synthesis"), ("COMPARISON", "compare"), ("OPPOSITE-SOURCE", "opposite"))

    def __init__(self, script: Script):
        self.script, self.models = script, []

    async def chat(self, model, messages, tools=None, think=None, options=None, *, format=None):
        self.models.append(model)
        user = messages[-1]["content"] if messages[-1]["role"] == "user" else messages[1]["content"]
        system = messages[0]["content"]
        kind = next((k for marker, k in self.KINDS if marker in user), "")
        return {"content": json.dumps(self.script(kind, system, user, format or {}))}
