"""
Does each request load the right built-in skill, and does an ordinary one load none? The engine's own search
(engine/memory/agent_skills.clear_match) on written requests; only embeddings, no chat model.

    python scripts/bench/skill_selection.py                                      Ollama's embedding model, on the CPU
    python scripts/bench/skill_selection.py --server http://127.0.0.1:8785       an OpenAI-compatible /v1/embeddings
    python scripts/bench/skill_selection.py --sets coding_dev --misses           one set, each miss with its two best

Sets (bench/skill_requests/<set>.json, {skill: [requests]}, "-" = needs no skill). Every request is invented:
  known_*        written with the first thirty skills, whose examples were corrected on them: they show a regression only
  coding_dev     coding requests written by somebody who had not read the skills; some examples were corrected on them
  coding_blind   the other half; since 2026-12-30 a few everyday requests resemble its own: no longer the honest score
  coding_blind2  written later by somebody who saw no skill, example or training request, first measured on the final
                 classifier: the honest score; never correct an example or a training request on it
  cases          the prompts of the skills' own evaluation cases (read from the skills, no file)
  train_*        what the classifier learns from (scripts/dev/train_skill_choice.py): never measured here
  tasks          the coding tasks of bench/suite_v2: which skill each one loads (a list to read, no right answer)

The skills on trial count too (agent.builtin_skills: all). Vectors are kept in --cache, so a second run costs seconds.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
import urllib.request
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

REQUESTS = ROOT / "bench" / "skill_requests"
NONE = "-"
CASES, TASKS = "cases", "tasks"
BATCH = 8
SAVE_EVERY = 25                           # batches


def request_sets() -> dict[str, dict[str, list[str]]]:
    from engine.memory.builtin_skills import FOLDER
    from engine.memory.skill_evals.cases import load_cases

    found = {path.stem: json.loads(path.read_text(encoding="utf-8")) for path in sorted(REQUESTS.glob("*.json"))
             if not path.name.startswith("train_")}
    skills = [path.parent for path in sorted(FOLDER.glob("*/SKILL.md"))]
    prompts = {folder.name: [case["prompt"] for case in load_cases(folder, folder.name)["cases"]] for folder in skills}
    found[CASES] = {name: texts for name, texts in prompts.items() if texts}
    return found


def task_prompts() -> dict[str, str]:
    import yaml

    return {path.parent.name: yaml.safe_load(path.read_text(encoding="utf-8"))["prompt"]
            for path in sorted((ROOT / "bench" / "suite_v2").glob("*/task.yaml"))}


class Embedder:
    """The client the search asks for vectors: Ollama on the CPU (the graphics card stays free) or a server."""

    def __init__(self, cache: Path, server: str = "", ollama: str = "http://127.0.0.1:11434"):
        self._file, self._server, self._ollama = cache / "requests.json", server, ollama
        self._known = json.loads(self._file.read_text()) if self._file.is_file() else {}

    def _post(self, model: str, texts: list[str]) -> list[list[float]]:
        url, body = (f"{self._server.rstrip('/')}/v1/embeddings", {"input": texts}) if self._server else \
            (f"{self._ollama}/api/embed", {"model": model, "input": texts, "options": {"num_gpu": 0}, "keep_alive": "5m"})
        request = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=300) as response:
            answer = json.load(response)
        return [row["embedding"] for row in sorted(answer["data"], key=lambda row: row["index"])] if self._server \
            else answer["embeddings"]

    async def embed(self, model: str, texts: list[str]) -> list[list[float]]:
        new = [text for text in dict.fromkeys(texts) if text not in self._known]
        for start in range(0, len(new), BATCH):
            part = new[start:start + BATCH]
            self._known.update(zip(part, await asyncio.to_thread(self._post, model, part)))
            if start + BATCH >= len(new) or start // BATCH % SAVE_EVERY == SAVE_EVERY - 1:     # a stopped run goes on
                self._file.write_text(json.dumps(self._known))
        return [self._known[text] for text in texts]


def services_of(client: Embedder, cache: Path, model: str) -> SimpleNamespace:
    from engine.memory import agent_skills, builtin_skills

    settings = SimpleNamespace(agent=SimpleNamespace(portable_skills=True, builtin_skills="all"),
                               memory=SimpleNamespace(embedding_model=model))
    library = agent_skills.AgentSkillLibrary(home=lambda: cache / "no-home", plugins=lambda: [],
                                             builtin=builtin_skills.folders, builtin_mode=lambda: "all",
                                             vectors_file=cache / "skills.npz")
    return SimpleNamespace(settings=settings, ollama=client, agent_skill_library=library)


async def outcome(services: SimpleNamespace, text: str) -> tuple[str, list[dict]]:
    """(the skill whose text the turn would load, "" for none; the two best with their scores)."""
    from engine.memory import agent_skills

    best = await agent_skills.search(services, text, None, min_similarity=-1, top_k=2)
    loaded = await agent_skills.clear_match(services, text, None)
    return (loaded or {}).get("name", ""), best


def summary(rows: list[tuple[str, str, str, list[dict]]]) -> dict:
    asked = [row for row in rows if row[0] != NONE]
    ordinary = [row for row in rows if row[0] == NONE]
    return {"requests": len(asked), "right": sum(want == got for want, got, _, _ in asked),
            "wrong": sum(bool(got) and want != got for want, got, _, _ in asked),
            "ordinary": len(ordinary), "disturbed": sum(bool(got) for _, got, _, _ in ordinary)}


async def measure(args) -> dict:
    client = Embedder(args.cache, args.server)
    services = services_of(client, args.cache, args.model)
    from engine.memory import agent_skills

    await agent_skills.search(services, "warm up", None)
    await services.agent_skill_library.examples.ready()
    report: dict[str, dict] = {}
    chosen = {name: requests for name, requests in request_sets().items() if not args.sets or name in args.sets}
    await client.embed(args.model, [text for requests in chosen.values() for texts in requests.values() for text in texts])
    for name, requests in chosen.items():
        rows = []
        for want, texts in requests.items():
            for text in texts:
                got, best = await outcome(services, text)
                rows.append((want, got, text, best))
                if args.misses and got != (want if want != NONE else ""):
                    print(f"  {name:<13} want {want:<20} got {got or 'none':<20} "
                          + ", ".join(f"{s['name']} {s['score']:.2f}" for s in best) + f" | {text[:110]}")
        report[name] = {**summary(rows), "skills": {
            want: f"{sum(w == g == want for w, g, _, _ in rows)}/{sum(w == want for w, _, _, _ in rows)}"
            for want in requests if want != NONE}}
    if not args.sets or TASKS in args.sets:
        report[TASKS] = {task: (await outcome(services, text))[0] for task, text in task_prompts().items()}
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--server", default="", help="address of an OpenAI-compatible embeddings server")
    parser.add_argument("--model", default="bge-m3")
    parser.add_argument("--sets", nargs="*", default=[])
    parser.add_argument("--misses", action="store_true")
    parser.add_argument("--cache", type=Path, default=Path(tempfile.gettempdir()) / "carlegid_skill_selection")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)
    report = asyncio.run(measure(args))
    if args.json:
        print(json.dumps(report, indent=1, ensure_ascii=False))
        return 0
    for name, row in report.items():
        if name == TASKS:
            print("tasks: " + ", ".join(f"{task} -> {skill}" for task, skill in row.items() if skill)
                  + f"; no skill: {sum(not skill for skill in row.values())} of {len(row)}")
        else:
            print(f"{name:<14} right {row['right']}/{row['requests']}, wrong {row['wrong']}, "
                  f"ordinary disturbed {row['disturbed']}/{row['ordinary']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
