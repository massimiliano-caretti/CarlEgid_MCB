"""
PC-5.3, what the evaluation gate asks and how its answers are judged (no model here: gate_job.py runs them).

  prompts        the held-out prompts: the FROZEN evaluation set (<data_dir>/training/frozen_evaluation/holdout.jsonl,
                 never trained on: frozen_holdout.py) or the run's own eval split (<data_dir of plan.json>/
                 validation.jsonl). Each chat example gives its messages up to the last user turn and the last
                 assistant turn as the reference; a fixed choice of `limit` of them (ordered by a hash of their text:
                 the same set every time, whatever the file's order)
  benchmarks     the capability evaluation the app already has (eval/*.jsonl through scripts/eval/eval_grading.py:
                 the same prompt, extraction and grading as run_eval.py --raw); "smoke" = its quick cases
  judge          the Arena's pairwise judgement on text: the two answers shown as A and B, then again swapped (the
                 position bias); WINNER: A | B | TIE; the pair's winner only when both orders agree, else a tie
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from engine.domains.science.mlresearch.training import run_files as files
from engine.domains.science.mlresearch.training.gate_rule import BASE, TIE, TUNED, scripts_module

SOURCES = ("holdout", "eval")
BENCHMARKS = ("smoke", "reasoning", "code", "security")
MAX_PROMPT_CHARS = 6000           # a longer conversation is left out (the answer would measure the context)
MAX_LIMIT = 200
SHOWN_CHARS = 2400                # text kept per answer in the record
JUDGE_OPTIONS = {"temperature": 0.0, "seed": 13, "num_predict": 300}     # the Arena's pairwise judge's own seed
JUDGE_PROMPT = """You compare two answers to the same request. Judge which answer serves the user better: correct, \
complete, clear, following the request (and its language). Length is not a merit by itself.

REQUEST:
{request}
{reference}
ANSWER A:
{first}

ANSWER B:
{second}

Reply with exactly two lines:
WINNER: A or B or TIE
REASON: one short sentence"""
_WINNER = re.compile(r"WINNER:\s*\**\s*(A|B|TIE)\b", re.IGNORECASE)
_REASON = re.compile(r"REASON:\s*(.+)", re.IGNORECASE)


# --------------------------------------------------------------------------- #
# The held-out prompts
# --------------------------------------------------------------------------- #

def frozen_file(settings: Any) -> Path:
    return Path(settings.paths.data_dir) / "training" / "frozen_evaluation" / "holdout.jsonl"


def eval_file(run_dir: Path) -> Path | None:
    prepared = files.read_json(Path(run_dir) / files.PLAN).get("data_dir")     # the run's prepared data, not data/
    return Path(prepared) / "validation.jsonl" if prepared else None


def source_file(settings: Any, run_dir: Path, source: str) -> Path | None:
    if source not in SOURCES:
        raise ValueError(f"source: one of {', '.join(SOURCES)}")
    return frozen_file(settings) if source == "holdout" else eval_file(run_dir)


def to_sample(example: dict) -> dict | None:
    """{"messages", "reference"} of one chat example (messages, or prompt / completion); None without a user turn."""
    if isinstance(example.get("messages"), list):
        messages = [m for m in example["messages"] if isinstance(m, dict) and m.get("role") in
                    ("system", "user", "assistant") and isinstance(m.get("content"), str)]
        last_user = max((i for i, m in enumerate(messages) if m["role"] == "user"), default=-1)
        if last_user < 0:
            return None
        after = [m["content"] for m in messages[last_user + 1:] if m["role"] == "assistant"]
        return {"messages": messages[:last_user + 1], "reference": after[0] if after else ""}
    prompt = example.get("prompt") or example.get("instruction") or example.get("question")
    if not isinstance(prompt, str) or not prompt.strip():
        return None
    extra = example.get("input")
    if isinstance(extra, str) and extra.strip():
        prompt = f"{prompt}\n\n{extra}"
    reference = example.get("completion") or example.get("output") or example.get("answer") or ""
    return {"messages": [{"role": "user", "content": prompt}], "reference": reference if isinstance(reference, str)
            else ""}


def _key(sample: dict) -> str:
    return hashlib.sha256(json.dumps(sample["messages"], sort_keys=True).encode("utf-8")).hexdigest()


def read_samples(path: Path | None) -> list[dict]:
    """Every usable sample of a JSONL file (unreadable lines and over-long conversations left out), deduplicated."""
    if path is None or not Path(path).is_file():
        return []
    found: dict[str, dict] = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        try:
            example = json.loads(line) if line.strip() else None
        except ValueError:
            continue
        sample = to_sample(example) if isinstance(example, dict) else None
        if sample and sum(len(m["content"]) for m in sample["messages"]) <= MAX_PROMPT_CHARS:
            key = _key(sample)
            found.setdefault(key, {"id": key[:12], **sample})
    return list(found.values())


def load_prompts(settings: Any, run_dir: Path, source: str, limit: int) -> list[dict]:
    """The fixed choice of `limit` samples of the source (fewer when the file has fewer)."""
    samples = read_samples(source_file(settings, run_dir, source))
    return sorted(samples, key=lambda sample: sample["id"])[:max(1, min(int(limit), MAX_LIMIT))]


def source_counts(settings: Any, run_dir: Path) -> dict[str, int]:
    """How many usable prompts each source has for this run (0: not offered)."""
    return {source: len(read_samples(source_file(settings, run_dir, source))) for source in SOURCES}


def prompt_text(messages: list[dict]) -> str:
    """The conversation as the judge and the page read it (the last user turn, after the earlier ones)."""
    return "\n\n".join(f"[{m['role']}] {m['content']}" if len(messages) > 1 else m["content"] for m in messages)


# --------------------------------------------------------------------------- #
# The benchmark (the app's capability evaluation)
# --------------------------------------------------------------------------- #

def _grading() -> Any:
    return scripts_module("eval_grading")


def benchmarks() -> list[dict]:
    """[{"id", "cases"}] of the benchmarks offered (an unreadable set: none)."""
    try:
        grading = _grading()
        cases, _errors = grading.load_cases()
    except Exception:                              # the eval folder missing in an install: no benchmark offered
        return []
    return [{"id": name, "cases": len(grading.select_cases(cases, name))} for name in BENCHMARKS
            if grading.select_cases(cases, name)]


def benchmark_cases(name: str) -> list[dict]:
    """The cases of one benchmark ([] for none); ValueError for an unknown name."""
    if not name:
        return []
    if name not in BENCHMARKS:
        raise ValueError(f"benchmark: one of {', '.join(BENCHMARKS)} (or none)")
    grading = _grading()
    cases, _errors = grading.load_cases()
    return grading.select_cases(cases, name)


def case_prompt(case: dict) -> str:
    return _grading().build_prompt(case)


def grade(case: dict, answer: str, truncated: bool = False) -> dict:
    """{"id", "status", "got"} of one case's answer (eval_grading.grade)."""
    graded = _grading().grade(case, answer, truncated)
    return {"id": case.get("id"), "status": graded.get("status"), "got": graded.get("got")}


# --------------------------------------------------------------------------- #
# The pairwise judge
# --------------------------------------------------------------------------- #

def judge_messages(sample: dict, first: str, second: str) -> list[dict]:
    reference = sample.get("reference") or ""
    shown = (f"\nA REFERENCE ANSWER FROM THE DATA (a guide, not the only right answer):\n{reference[:SHOWN_CHARS]}\n"
             if reference else "")
    prompt = JUDGE_PROMPT.format(request=prompt_text(sample["messages"])[:MAX_PROMPT_CHARS], reference=shown,
                                 first=first[:SHOWN_CHARS], second=second[:SHOWN_CHARS])
    return [{"role": "user", "content": prompt}]


def parse_vote(text: str) -> tuple[str | None, str]:
    """("A" | "B" | "TIE" | None, the reason) of a judge's reply."""
    found, reason = _WINNER.search(text or ""), _REASON.search(text or "")
    return (found.group(1).upper() if found else None), (reason.group(1).strip()[:300] if reason else "")


def winner(base_first: str | None, tuned_first: str | None) -> str | None:
    """The pair's winner from the two orders: base shown as A, then tuned shown as A. None: a vote unreadable."""
    if base_first is None or tuned_first is None:
        return None
    first = {"A": BASE, "B": TUNED, "TIE": TIE}[base_first]
    second = {"A": TUNED, "B": BASE, "TIE": TIE}[tuned_first]
    return first if first == second else TIE


def shown(text: str) -> str:
    return text if len(text) <= SHOWN_CHARS else text[:SHOWN_CHARS] + " …"
