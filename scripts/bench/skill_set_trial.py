"""
The built-in skills on trial (engine/memory/builtin_skills, `carlegid-trial: "true"`) with and without: does CarlEgid do
the job better when the procedure is in its prompt? One evaluation case per skill, as a chat of a staging copy.

    python scripts/bench/skill_set_trial.py                                   the plan, no model
    python scripts/bench/skill_set_trial.py --run --out DIR [--facts F]       GPU: only with the owner's go

Two arms, the same request, files, seed and time cap: OFF = agent.builtin_skills "proven" (today), ON = "all". The cases
are split into three groups run as OFF 1 | ON 1+2 | OFF 2+3 | ON 3, so a drift of the machine does not favour an arm and
a run cut short still holds whole pairs. Every result is kept in OUT: a second start goes on from there. A turn stopped
because the owner started a chat is run again, never counted.

Grading is blind and comes after the runs: the case's own checks (scripts in a sandbox, patterns, files), and for the
other statements the same model reading the task, the answer and the files, never the arm.

Rule, fixed before the run (RULE): the set is proposed only if at least MIN_SHARE of the pairs are complete, the skill's text
really was in the prompt of MIN_LOADED of the ON runs, the mean gain of the case scores is at least MIN_GAIN and the
one-sided 95 % bootstrap bound of that gain is above 0. Then each skill whose own case did not get worse is proposed on;
the others stay off. One run per case says little about a single skill: the set carries the evidence. No setting and no
skill is changed: the report is the owner's to accept.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import shutil
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for folder in (ROOT, ROOT / "scripts" / "trials", ROOT / "scripts" / "bench"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import trial_common as common  # noqa: E402

TRIAL = "skill-set"
# Two groups, each within the owner's five hours: `--group coding`, `--group other`
CODING = frozenset({"add-tests", "build-mcp-server", "ci-pipeline", "connect-api", "deploy-app", "design-api",
                    "finish-project", "full-application", "git-rescue", "hard-bug", "package-release", "performance-tuning",
                    "project-docs", "safe-refactor", "security-audit", "understand-project", "upgrade-migration",
                    "web-app-check"})
OFF, ON = "off", "on"
MODES = {OFF: "proven", ON: "all"}
SEED = 4242
TURN_CAP_S = 420.0
LONG_CAP_S = 600.0                      # the cases that render or build a game (their own limit is 900 s)
BUDGET_MIN = 280.0                      # no turn starts past it (the owner's 5 hours, with the grading)
GRADE_MIN = 12.0
MIN_SHARE, MIN_LOADED, MIN_GAIN = 0.8, 0.65, 0.05    # complete pairs of the cases, of them loaded, mean gain
VECTORS_WAIT_S = 1200.0
POKE_S = 125.0                          # skill_examples.RETRY_AFTER_S after a failure, then another turn asks again
NONE_LOADED_STOP = 5                      # requests with the skills on, none loaded: the run stops there
MAX_DELIVERED = 200 * 1024 * 1024
RULE = (f"complete pairs for {MIN_SHARE:.0%} of the cases, the skill in the prompt of {MIN_LOADED:.0%} of the ON runs, mean gain >= "
        f"{MIN_GAIN:.2f} and its one-sided 95 % bound > 0; then the skills whose own case did not get worse")
# What the owner's CarlEgid has on and a job needs; the rest are the defaults, the same in both arms
SETTINGS = {"scene3d": {"enabled": True}, "agent": {"permissions": {"create_3d_scene": "auto"}}}


def cases() -> dict[str, dict]:
    """{skill: its first valid case} of the skills on trial."""
    from engine.memory.builtin_skills import FOLDER
    from engine.memory.agent_skills import parse_skill_file
    from engine.memory.skill_evals.cases import read_case

    found = {}
    for file in sorted(FOLDER.glob("*/SKILL.md")):
        skill = parse_skill_file(file.read_text(encoding="utf-8"))
        folders = sorted(path for path in (file.parent / "evals").glob("*") if path.is_dir())
        if skill is not None and skill.trial and folders:
            case = read_case(folders[0])
            if not case["errors"]:
                found[skill.name] = case
    return found


def segments(names: list[str]) -> list[tuple[str, list[str]]]:
    """OFF 1 | ON 1+2 | OFF 2+3 | ON 3."""
    size = -(-len(names) // 3)
    one, two, three = names[:size], names[size:2 * size], names[2 * size:]
    return [(arm, part) for arm, part in ((OFF, one), (ON, one + two), (OFF, two + three), (ON, three)) if part]


def cap_of(case: dict) -> float:
    wanted = float(case["settings"].get("timeout_seconds") or TURN_CAP_S)
    return LONG_CAP_S if wanted > LONG_CAP_S else min(wanted, TURN_CAP_S)


# --------------------------------------------------------------------------- #
# The runs
# --------------------------------------------------------------------------- #

def loaded_skills(data_dir: Path, conversation_id: str) -> list[str]:
    """The skills whose text was in the prompt, from the chat's traces (event `skill_loaded`, loop_run.py)."""
    found = []
    for path in sorted(data_dir.rglob(f"traces/{conversation_id}/*.jsonl")):
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if '"skill_loaded"' in line:
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if record.get("kind") == "skill_loaded" and record.get("skill"):
                    found.append(str(record["skill"]))
    return found


def media_files(data_dir: Path) -> set[Path]:
    return {path for path in data_dir.glob("*/media/**/*") if path.is_file() and not path.is_symlink()}


def deliver(files: set[Path], outputs: Path) -> list[str]:
    """What CarlEgid delivered in the chat instead of the folder (videos, sounds, documents), beside the run's files."""
    names = []
    for path in sorted(files):
        if path.stat().st_size <= MAX_DELIVERED and not path.name.startswith("."):
            target = outputs / "delivered_in_chat" / path.name
            target.parent.mkdir(exist_ok=True)
            shutil.copy2(path, target)
            names.append(path.name)
    return names


def unchanged(case: dict, outputs: Path) -> list[str]:
    """The input files still as they were: the only ones that are not the run's work."""
    root = Path(case["folder"]) / "files"
    return [name for name in case["files"]
            if (outputs / name).is_file() and (outputs / name).read_bytes() == (root / name).read_bytes()]


def run_case(client, engine_folder: Path, model: str, skill: str, case: dict, outputs: Path) -> dict:
    """One chat; {} when the owner's chat stopped it (run again later)."""
    import coding_agent_staging as staging
    from engine.memory.skill_evals.executor import copy_inputs

    if outputs.exists():                                   # a run cut short: its folder is this trial's own
        shutil.rmtree(outputs)
    outputs.mkdir(parents=True)
    copy_inputs(case, ROOT, outputs)
    data = engine_folder / "data"
    before = media_files(data)
    conversation = staging.new_chat(client, model, outputs)
    found = staging.turn(client, conversation, model, case["prompt"], staging.inside(outputs), cap_s=cap_of(case),
                         answer_chars=20_000, options={"language": "it", "seed": SEED, "effort": "auto"})
    if found["stopped"] not in ("", "time cap"):
        return {}
    delivered = deliver(media_files(data) - before, outputs)
    return {"skill": skill, "seconds": found["wall_s"], "stopped": found["stopped"], "answer": found["answer"],
            "tools": [call["name"] for call in found["tool_calls"]], "denied": [a["tool"] for a in found["permissions"]
                                                                              if a["decision"] == "deny"],
            "errors": found["errors"], "loaded": loaded_skills(data, conversation), "delivered": delivered,
            "inputs": unchanged(case, outputs)}


def vectors_missing(file: Path, model: str) -> int:
    """How many vectors of the skills on trial and of the everyday requests are not in the file yet for this embedding
    model, looked up as the engine does (a file full of another model's vectors helps nobody): with one missing its skill
    never loads."""
    from engine.agents.tool_choice import embedding_cache
    from engine.memory import skill_choice, skill_examples
    from engine.memory.agent_skills import parse_skill_file
    from engine.memory.builtin_skills import FOLDER

    skills = [parse_skill_file(path.read_text(encoding="utf-8")) for path in sorted(FOLDER.glob("*/SKILL.md"))]
    choice = skill_choice.for_model(model)
    skills = [skill for skill in skills if skill.examples and not (choice and choice.knows(skill.name))]
    if not skills:                             # the classifier shipped with CarlEgid judges them all: nothing to wait for
        return 0
    texts = set(skill_examples.ordinary_requests())
    texts |= {text for skill in skills if skill and skill.examples for text in skill_examples.ExampleVectors._texts(skill)}
    known = embedding_cache.load(file)
    return sum(skill_examples.ExampleVectors._key(model, text) not in known for text in texts)


def embedding_model_of(engine_folder: Path) -> str:
    """The embedding model of a staging copy: the one its engine looks the vectors up with."""
    import yaml
    from engine.core.settings import MemorySettings

    config = yaml.safe_load((engine_folder / "settings.yaml").read_text(encoding="utf-8")) or {}
    return (config.get("memory") or {}).get("embedding_model") or MemorySettings().embedding_model


def warm_up(client, engine_folder: Path, model: str, arm: str, kept: Path, log=print) -> None:
    """One turn outside the measures: the model loaded, the vectors of the tools computed once for every copy (`kept`)
    and, in the ON arm, the ones of the skills' examples: without them no skill loads (skill_examples.py)."""
    import coding_agent_staging as staging

    cache, embeddings = engine_folder / "data" / "cache", embedding_model_of(engine_folder)
    started = time.monotonic()
    while True:                             # a turn starts the background work, or goes on with what a timeout left
        staging.turn(client, staging.new_chat(client, model, None), model, "Rispondi solo: pronto.",
                     lambda *_: "deny", cap_s=600, options={"language": "it"})
        waiting = time.monotonic()
        while arm == ON and vectors_missing(cache / "skill_vectors.npz", embeddings) and time.monotonic() - waiting < POKE_S:
            time.sleep(5)
        missing = vectors_missing(cache / "skill_vectors.npz", embeddings) if arm == ON else 0
        if not missing:
            break
        if time.monotonic() - started > VECTORS_WAIT_S:
            raise RuntimeError(f"{missing} vectors of the skills' examples not computed: their skills could not load")
    if cache.is_dir():
        shutil.copytree(cache, kept, dirs_exist_ok=True)
    log(f"{arm.upper()} copy warm in {time.monotonic() - started:.0f} s")


def none_loads(results: dict) -> bool:
    """True when the ON arm has run enough requests to see that its skills do not reach the model at all."""
    on = [row for row in results.values() if row["arm"] == ON]
    return len(on) >= NONE_LOADED_STOP and not any(row["loaded"] for row in on)


def run(args, todo_cases: dict[str, dict], results: dict, save, log=print, wait=None) -> None:
    import coding_agent_staging as staging
    from engine.core.settings import merge_config

    if wait is None:
        from trial_next_cut import wait_if_paused as wait
    started, paused = time.monotonic(), 0.0

    def time_for(skill: str) -> bool:
        return (time.monotonic() - started - paused) / 60 + cap_of(todo_cases[skill]) / 60 <= args.budget_min

    for arm, names in segments(list(todo_cases)):
        todo = [name for name in names if f"{arm}/{name}" not in results]
        if not todo:
            continue
        if not time_for(todo[0]):
            log(f"{args.budget_min:g} minutes used: no new turn")
            return
        paused += wait(log=log)
        overlay = merge_config(SETTINGS, {"agent": {"builtin_skills": MODES[arm]}})
        with staging.staging_engine(args.out / "stage", arm, overlay, args.out / "cache") as (client, folder, _seconds):
            warm_up(client, folder, args.model, arm, args.out / "cache", log)
            for name in todo:
                row: dict = {}
                while not row:
                    paused += wait(log=log)
                    if not time_for(name):
                        log(f"{args.budget_min:g} minutes used: no new turn")
                        return
                    row = run_case(client, folder, args.model, name, todo_cases[name], args.out / "runs" / name / arm)
                results[f"{arm}/{name}"] = {"arm": arm, **row}
                save()
                log(f"  {arm:<3} {name:<26} {row['seconds']:>6.1f} s  tools {len(row['tools']):>2}  "
                    f"skill {', '.join(row['loaded']) or '-'}{'  ' + row['stopped'] if row['stopped'] else ''}")
                if none_loads(results):
                    raise RuntimeError(f"no skill loaded in the first {NONE_LOADED_STOP} requests with the skills on: "
                                       "the comparison would measure nothing")


# --------------------------------------------------------------------------- #
# The grading
# --------------------------------------------------------------------------- #

def ollama_asker(url: str):
    from engine.memory.skill_evals.model_ask import OPTIONS, ModelAnswerError, parse

    def post(body: dict) -> str:
        request = urllib.request.Request(f"{url}/api/chat", json.dumps(body).encode(),
                                         {"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=300) as response:
            return str((json.loads(response.read()).get("message") or {}).get("content") or "")

    async def ask(model: str, messages: list[dict], schema: dict) -> dict:
        body = {"model": model, "messages": messages, "stream": False, "think": False, "format": schema,
                "options": {**OPTIONS, "temperature": 0, "seed": SEED, "num_ctx": 16384}}
        try:
            return parse(await asyncio.to_thread(post, body))
        except OSError as exc:
            raise ModelAnswerError(f"the grader did not answer: {exc}") from exc
    return ask


def grade_all(args, found: dict[str, dict], results: dict, save, ask, log=print, wait=lambda **_: 0.0) -> None:
    from engine.memory.skill_evals import graders

    # Both arms of a case one after the other, the order alternating: nothing says which is which
    for index, name in enumerate(found):
        for arm in ((OFF, ON) if index % 2 else (ON, OFF)):
            row = results.get(f"{arm}/{name}")
            if row is None or "score" in row:
                continue
            wait(log=log)
            graded = asyncio.run(graders.grade(found[name], args.out / "runs" / name / arm, row["answer"], ask,
                                               args.model, set(row["inputs"])))
            if any(e["grader"] == "model" and e["evidence"].startswith("no verdict") for e in graded["expectations"]):
                log(f"  {arm} {name}: the grader gave no verdict, left ungraded")
                continue
            row.update(score=graded["summary"]["pass_rate"], expectations=graded["expectations"])
            save()


# --------------------------------------------------------------------------- #
# The decision
# --------------------------------------------------------------------------- #

def lower_bound(gains: list[float], samples: int = 10_000) -> float:
    """One-sided 95 % bootstrap bound of the mean gain."""
    chance = random.Random(SEED)
    means = sorted(sum(chance.choices(gains, k=len(gains))) / len(gains) for _ in range(samples))
    return means[int(samples * 0.05)]


def decide(results: dict, cases_count: int) -> dict:
    names = sorted({key.split("/", 1)[1] for key in results})
    pairs = {name: (results[f"{OFF}/{name}"], results[f"{ON}/{name}"]) for name in names
             if "score" in results.get(f"{OFF}/{name}", {}) and "score" in results.get(f"{ON}/{name}", {})}
    table = [{"skill": name, "off": off["score"], "on": on["score"], "gain": round(on["score"] - off["score"], 4),
              "loaded": name in on["loaded"], "seconds_off": off["seconds"], "seconds_on": on["seconds"]}
             for name, (off, on) in pairs.items()]
    report = {"rule": RULE, "pairs": len(table), "table": table, "propose_on": [], "keep_off": names}
    if not table:
        return {**report, "verdict": "not_measured", "reason": "no complete pair"}
    gains = [row["gain"] for row in table]
    loaded = sum(row["loaded"] for row in table) / len(table)
    report.update(mean_off=round(sum(r["off"] for r in table) / len(table), 4),
                  mean_on=round(sum(r["on"] for r in table) / len(table), 4),
                  mean_gain=round(sum(gains) / len(gains), 4), bound=round(lower_bound(gains), 4),
                  loaded=round(loaded, 4), better=sum(g > 0 for g in gains), worse=sum(g < 0 for g in gains),
                  seconds_off=round(sum(r["seconds_off"] for r in table), 1),
                  seconds_on=round(sum(r["seconds_on"] for r in table), 1),
                  wrong_skill=sorted(name for name, (_, on) in pairs.items() if on["loaded"] and name not in on["loaded"]))
    if len(table) < MIN_SHARE * cases_count:
        return {**report, "verdict": "not_measured", "reason": f"{len(table)} complete pairs of {cases_count} cases"}
    if loaded < MIN_LOADED:
        return {**report, "verdict": "not_measured", "reason": f"the skill was loaded in {loaded:.0%} of the ON runs"}
    if report["mean_gain"] < MIN_GAIN or report["bound"] <= 0:
        return {**report, "verdict": "keep_off", "reason": f"mean gain {report['mean_gain']:+.3f}, bound "
                                                           f"{report['bound']:+.3f}"}
    chosen = [row["skill"] for row in table if row["gain"] >= 0 and row["loaded"]]
    return {**report, "verdict": "propose", "reason": f"mean gain {report['mean_gain']:+.3f}, bound {report['bound']:+.3f}",
            "propose_on": chosen, "keep_off": [name for name in names if name not in chosen]}


def report_text(report: dict) -> str:
    lines = [f"Built-in skills with and without: {report['verdict']} ({report['reason']})", f"rule: {report['rule']}"]
    if report["pairs"]:
        lines.append(f"score {report['mean_off']:.2f} -> {report['mean_on']:.2f}; better {report['better']}, worse "
                     f"{report['worse']} of {report['pairs']}; loaded {report['loaded']:.0%}; time "
                     f"{report['seconds_off'] / 60:.0f} -> {report['seconds_on'] / 60:.0f} min")
        lines += [f"  {row['skill']:<26} {row['off']:.2f} -> {row['on']:.2f}  {row['gain']:+.2f}"
                  f"{'' if row['loaded'] else '  (skill not loaded)'}" for row in report["table"]]
    if report["propose_on"]:
        lines.append(f"proposed on: {', '.join(report['propose_on'])}")
    lines.append("nothing was changed: the owner decides")
    return "\n".join(lines)


def plan_text(found: dict[str, dict], args) -> str:
    worst = 2 * sum(cap_of(case) for case in found.values()) / 60
    order = " | ".join(f"{arm.upper()} {len(names)}" for arm, names in segments(list(found)))
    return (f"{len(found)} cases x 2 arms on {args.model}: {order}\nat most {worst:.0f} min of turns if every one reached "
            f"its cap, no turn past {args.budget_min:g} min, then about {GRADE_MIN:g} min of grading\nrule: {RULE}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0].strip())
    parser.add_argument("--run", action="store_true", help="really run (GPU): the owner's go; default: the plan")
    parser.add_argument("--model", default="qwen3.5:9b")
    parser.add_argument("--out", type=Path, default=ROOT / "data" / "trials" / TRIAL)
    parser.add_argument("--checkpoint", type=Path, default=None, help="default: OUT/results.json")
    parser.add_argument("--facts", type=Path, default=None, help="the JSON the runner reads back")
    parser.add_argument("--budget-min", type=float, default=BUDGET_MIN)
    parser.add_argument("--group", choices=("all", "coding", "other"), default="all")
    parser.add_argument("--only", default="", help="some skills, comma separated (a check of the script)")
    parser.add_argument("--ollama", default="http://127.0.0.1:11434")
    args = parser.parse_args(argv)
    found = {name: case for name, case in cases().items() if (not args.only or name in args.only.split(","))
             and (args.group == "all" or (name in CODING) == (args.group == "coding"))}
    print(plan_text(found, args), flush=True)
    if not args.run:
        return 0
    from trial_next_cut import wait_if_paused

    common.finish_on_sigterm()
    args.out = args.out.resolve()
    args.out.mkdir(parents=True, exist_ok=True)
    checkpoint = args.checkpoint or args.out / "results.json"
    kept = json.loads(checkpoint.read_text(encoding="utf-8")) if checkpoint.is_file() else {}
    results = kept.get("results", {}) if kept.get("model") == args.model else {}

    def log(line: str) -> None:
        print(line, flush=True)

    def save() -> None:
        temporary = checkpoint.with_suffix(".tmp")
        temporary.write_text(json.dumps({"model": args.model, "results": results}, indent=1, ensure_ascii=False),
                             encoding="utf-8")
        temporary.replace(checkpoint)

    if results:
        log(f"going on: {len(results)} run(s) kept")
    error = ""
    try:
        run(args, found, results, save, log)
        grade_all(args, found, results, save, ollama_asker(args.ollama), log, wait_if_paused)
    except KeyboardInterrupt:
        error = "stopped (cap, pause or Ctrl+C)"
    except Exception as exc:                                # noqa: BLE001 - the trial records any failure
        error = f"{type(exc).__name__}: {exc}"
    report = decide(results, len(found))
    text = report_text(report) + (f"\nstopped early: {error}" if error else "")
    (args.out / "report.json").write_text(json.dumps({**report, "error": error}, indent=1), encoding="utf-8")
    (args.out / "report.txt").write_text(text + "\n", encoding="utf-8")
    status = "not_measured" if report["verdict"] == "not_measured" else "passed"
    common.write_facts(args.facts or args.out / "facts.json", status,
                       {key: report.get(key) for key in ("verdict", "pairs", "mean_off", "mean_on", "mean_gain", "bound",
                                                         "loaded", "better", "worse")}, text)
    log(text)
    return 0 if status == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
