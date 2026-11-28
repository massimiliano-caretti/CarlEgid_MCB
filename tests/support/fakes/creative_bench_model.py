"""
A deterministic fake of the small model for the creativity bench (no network, no real model): it answers R3's
GENERATE and EXPLORE prompts and the bench's materialisation prompts by recognising them. Its replies depend only on
the prompt and the options (seed, temperature), so two runs with the same seeds are identical. It reports token
counts (`last_usage`) like the script's Ollama client.

  ideas      each joins a content word of the material with a use from USES (a hot temperature picks from the
             rarer end); some uses are the TYPICAL answers of a task, so the audit has something to catch
  ratings    usefulness from a hash of the idea; coherent 4
  code       the reference solution (tests/support/creative_bench_references.py) or a wrong one, by the seed
  math       a known answer, a NEW valid one, or an invalid one, by the seed
"""

from __future__ import annotations

import hashlib
import json
import re

from tests.support.creative_bench_references import REFERENCES

USES = ["a doorstop", "a paperweight", "a garden step", "a small drum for music lessons", "a heat store for a cold "
        "night", "a mould to print patterns in clay", "a counterweight for a lever", "a weight for exercise",
        "a stand for a phone camera", "an anchor for a tiny raft", "a sundial marker", "a nest box for insects"]
NEW_ANSWERS = {"math.egyptian_five": [2, 4, 8, 12, 24], "math.fraction_between": [11, 24],
               "math.pair_squares": [2, 34, 47], "math.pythagorean_seven": [14, 48, 50],
               "math.magic_square": [[13, 18, 17], [20, 16, 12], [15, 14, 19]], "math.digits_once": [182, 394, 576]}
WRONG_CODE = "def encode(s):\n    return s\n\ndef decode(t):\n    return t\n"


def _hash(*parts) -> int:
    return int(hashlib.sha256("|".join(str(part) for part in parts).encode()).hexdigest()[:8], 16)


class FakeBenchModel:
    def __init__(self, tasks: list[dict], fail_after: int | None = None):
        self.by_prompt = {" ".join(task["prompt"].split()): task for task in tasks}
        self.calls: list[dict] = []
        self.last_usage: dict | None = None
        self.fail_after = fail_after

    def __call__(self, model: str, prompt: str, schema: dict | None, options: dict) -> str:
        if self.fail_after is not None and len(self.calls) >= self.fail_after:
            raise ConnectionError("the fake model went away")
        self.calls.append({"model": model, "prompt": prompt, "options": dict(options)})
        reply = self._reply(prompt, options)
        self.last_usage = {"prompt_tokens": len(prompt) // 4, "completion_tokens": len(reply) // 4}
        return reply

    def _task(self, prompt: str) -> dict | None:
        match = re.search(r"Task: (.*?)\nApproach", prompt, re.DOTALL)
        return self.by_prompt.get(" ".join(match.group(1).split())) if match else None

    def _reply(self, prompt: str, options: dict) -> str:
        seed, hot = int(options.get("seed") or 0), float(options.get("temperature") or 0) > 1.0
        if prompt.startswith("Judge these candidate ideas"):
            listed = re.findall(r"^(\d+)\. (.*)$", prompt, re.MULTILINE)
            return json.dumps({"ratings": [{"n": int(n), "useful": 1 + _hash(text) % 5, "coherent": 4,
                                            "resolves": False, "use": f"try {text[:40]}"} for n, text in listed]})
        if '{"code"' in prompt:
            task = self._task(prompt)
            good = task is not None and seed % 3 != 0
            return json.dumps({"code": REFERENCES[task["id"]] if good else WRONG_CODE})
        if '{"answer"' in prompt:
            task = self._task(prompt) or {}
            choice = seed % 3
            answer = (task.get("known") or [[1]])[0] if choice == 0 else NEW_ANSWERS.get(task.get("id"), [1]) \
                if choice == 1 else [1, 1]
            return json.dumps({"answer": answer, "why": "computed"})
        material = re.search(r'Material 1: "(.*?)"', prompt)
        words = [word for word in re.findall(r"[a-z]{4,}", (material.group(1) if material else "thing").lower())]
        second = re.search(r'Material 2: "(.*?)"', prompt)
        other = [word for word in re.findall(r"[a-z]{4,}", (second.group(1) if second else "").lower())
                 if "none" not in word]
        count = int(re.search(r"Give (\d+) different", prompt).group(1))
        ideas = []
        for index in range(count):
            pick = _hash(seed, index) % len(USES)
            if hot:
                pick = len(USES) - 1 - pick % 6
            first = words[_hash(seed, index, "w") % len(words)] if words else "thing"
            joined = f" with {other[_hash(seed, index, 'o') % len(other)]}" if other else ""
            ideas.append({"idea": f"use the {first} as {USES[pick]}{joined}", "blend": first})
        return json.dumps({"ideas": ideas})
