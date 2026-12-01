"""
Could a stored workflow example ever reach the coding bench's tasks? (agent.workflow_examples, T11.)

A coding turn of a small model gets a stored workflow only when the stored request is at least MIN_SIMILARITY
(engine/agents/tool_choice/workflow_examples.py) similar to its own, by the embedding model of memory.embedding_model.
Benchmark turns never store one (frozen memory, autonomous), so an A/B of the switch needs a store seeded from OTHER
tasks: this probe embeds the prompts of the coding suites (bench/tasks = v1, bench/suite_v2, bench/suite_micro) and
reports, for every task, the most similar prompt of ANOTHER task (any suite) and how many tasks reach the threshold.
No model call but the embeddings; with --cpu the embedding model runs on the CPU (Ollama num_gpu 0: the shared GPU is
not used). Nothing is written but --out.

    python scripts/eval/workflow_example_reach.py --cpu [--out FILE]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import httpx
import yaml

PROJECT_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_DIR))
SUITES = {"v1": PROJECT_DIR / "bench" / "tasks", "v2": PROJECT_DIR / "bench" / "suite_v2",
          "micro": PROJECT_DIR / "bench" / "suite_micro"}


def prompts(suites: dict[str, Path] = SUITES) -> dict[str, str]:
    """{suite/task: prompt} of every task.yaml with a prompt."""
    found = {}
    for suite, folder in suites.items():
        for task in sorted(folder.glob("*/task.yaml")):
            prompt = (yaml.safe_load(task.read_text(encoding="utf-8")) or {}).get("prompt")
            if prompt:
                found[f"{suite}/{task.parent.name}"] = str(prompt).strip()
    return found


def reach(vectors: dict[str, list[float]], threshold: float) -> dict:
    """Per task its nearest OTHER task and cosine; the tasks whose nearest reaches the threshold."""
    from engine.agents.tool_choice.workflow_examples import cosines

    names = list(vectors)
    nearest = {}
    for name in names:
        others = [other for other in names if other != name]
        scores = cosines(vectors[name], [vectors[other] for other in others])
        best = int(scores.argmax())
        nearest[name] = {"nearest": others[best], "cosine": round(float(scores[best]), 3)}
    reached = sorted(name for name, row in nearest.items() if row["cosine"] >= threshold)
    values = sorted(row["cosine"] for row in nearest.values())
    return {"threshold": threshold, "tasks": len(names), "reached": reached,
            "nearest_max": values[-1] if values else None, "nearest_median": values[len(values) // 2] if values else None,
            "per_task": nearest}


def embed(texts: list[str], model: str, ollama: str, cpu: bool) -> list[list[float]]:
    body = {"model": model, "input": texts, "keep_alive": 0, **({"options": {"num_gpu": 0}} if cpu else {})}
    response = httpx.post(f"{ollama}/api/embed", json=body, timeout=600)
    response.raise_for_status()
    return response.json()["embeddings"]


def main(argv: list[str] | None = None) -> int:
    from engine.agents.tool_choice.workflow_examples import MIN_SIMILARITY

    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--model", default="bge-m3", help="the embedding model (memory.embedding_model)")
    parser.add_argument("--ollama", default="http://127.0.0.1:11434")
    parser.add_argument("--cpu", action="store_true", help="embed on the CPU (num_gpu 0): the GPU is not used")
    parser.add_argument("--threshold", type=float, default=MIN_SIMILARITY)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    found = prompts()
    vectors = dict(zip(found, embed(list(found.values()), args.model, args.ollama, args.cpu)))
    result = {"model": args.model, "cpu": args.cpu, **reach(vectors, args.threshold)}
    text = json.dumps(result, indent=1, ensure_ascii=False)
    if args.out:
        args.out.write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
