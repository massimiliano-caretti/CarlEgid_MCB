"""
Offline structural measurement (AR-33 tier a): what a structural merge changed in the size and speed of the engine,
without any model. Run it by hand after every structural merge:

    python scripts/dev/structural_measure.py [--repeat 5] [--suites] [--baseline COMMIT] [--gate]

It records, for the checked-out commit:
  schema   the estimated tokens of the tool schemas (the sets of tests/unit/tools/framework/test_schema_tokens.py:
           default_tools, the hot conversation / coding sets, each domain agent and specialist run);
  prompt   the requests of fixed fixture turns (a conversation, a coding turn on a small project, a delegation to a
           built-in specialist and to a domain agent) assembled by the real ChatRunner / specialist runner with a
           scripted fake model and fake services in a temporary data folder: system prompt, messages and tool schemas
           of the first request, and the whole turn (every request it sends);
  time     engine import time (`import engine.app.main`) and start time (settings + create_app + build_services on
           an existing data folder; the first start, which creates the database, apart), each in a fresh subprocess,
           repeated, median;
  suite    with --suites only: the wall time of a fixed set of targeted test suites;
  modules  engine modules loaded and the process RSS after the import and after the start (I217 M0 d);
  micro    the engine micro-benchmarks of bench/engine_micro (median seconds of fixed inputs, I217 M0 c).

The result goes to data/bench/structural/<commit>.json (`--out-dir` elsewhere, `--no-save` prints only) and is
compared with the previous recorded commit (the latest file of that folder, or --baseline): a table of every metric,
its delta and a verdict (scripts/bench/bench_gate.py rules, thresholds below). --gate: exit code 1 when a metric regressed.
Nothing here calls a model or the network (the fixture turns run under the test suite's network guard); the real
data/ folder is never read or written except the output file.

The live tier (b) belongs to the GPU campaign: TODO.md AR-33.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import os
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.bench.bench_gate import RESOURCE, TIME, Limits, compare_metric, format_rows, gate_code  # noqa: E402

OUT_DIR = ROOT / "data" / "bench" / "structural"
SCHEMA_TEST = ROOT / "tests" / "unit" / "tools" / "framework" / "test_schema_tokens.py"
REPEAT = 5
# Thresholds: a metric is flagged when it grows by more than the percentage AND by more than the floor (bench_gate)
TOKEN_LIMITS = Limits(resource_pct=2.0, resource_floor_mb=20)          # tokens: the schema ratchet's 2%
TIME_LIMITS = Limits(regression_pct=20.0, time_floor_s=0.25)           # import / start seconds
SUITE_LIMITS = Limits(regression_pct=25.0, time_floor_s=5.0)           # targeted suites, seconds
MICRO_LIMITS = Limits(regression_pct=25.0, time_floor_s=0.005)         # micro-benchmarks, seconds
LOAD_LIMITS = Limits(resource_pct=5.0, resource_floor_mb=10)           # engine modules (count) and RSS (MB)
# The targeted suites of --suites: the structure, the tool framework, prompt assembly, the agent loop and delegation
SUITES = {
    "structure": ["tests/test_structure.py"],
    "tool_framework": ["tests/unit/tools/framework"],
    "prompts": ["tests/unit/agents/prompts"],
    "prefix_cache": ["tests/unit/llm/context/test_turn_prefix_extension.py"],
    "delegation": ["tests/unit/agents/delegation"],
}
FIXTURE_MODEL = "structural-fixture"
CONVERSATION_MESSAGE = "Tell me a fun fact about owls, and how far they can turn their heads."
CODING_MESSAGE = ("tests/test_slug.py::test_accented_titles fails: slugify drops the accented letters instead of "
                  "transliterating them. Fix the bug in slugkit without renaming the public functions.")
DELEGATIONS = (("researcher", "Find the opening hours of the city library and summarise them."),
               ("chemistry", "Compute the pH of a 0.1 M acetic acid solution (Ka 1.8e-5)."))
SLUGKIT = ('"""Slugs for titles."""\nimport re\n\n_SEPARATORS = re.compile(r"[^a-z0-9]+")\n\n\n'
           'def slugify(title: str) -> str:\n    return _SEPARATORS.sub("-", title.lower()).strip("-")\n')
SLUG_TESTS = ('from slugkit import slugify\n\n\ndef test_accented_titles():\n'
              '    assert slugify("Caf\\u00e9 Cr\\u00e8me") == "cafe-creme"\n')


# --------------------------------------------------------------------------- #
# Schema tokens
# --------------------------------------------------------------------------- #

def _schema_module():
    spec = importlib.util.spec_from_file_location("structural_schema_tokens", SCHEMA_TEST)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def schema_metrics(current: dict[str, dict[str, int]]) -> dict[str, int]:
    """The compared schema numbers of test_schema_tokens.current_tokens(): the main sets, totals and the largest run."""
    sets = current["sets"]
    domain = [tokens for name, tokens in sets.items() if name.startswith("domain:")]
    specialist = [tokens for name, tokens in sets.items() if name.startswith("specialist:")]
    metrics = {f"schema.{name}": sets[name] for name in ("default_tools", "hot:conversation", "hot:coding")
               if name in sets}
    metrics.update({"schema.all_tools": sum(current["tools"].values()), "schema.domain_sets": sum(domain),
                    "schema.specialist_sets": sum(specialist), "schema.largest_run": max(domain + specialist, default=0)})
    return metrics


# --------------------------------------------------------------------------- #
# Fixture turns (child process: isolated settings, fake model, network guard)
# --------------------------------------------------------------------------- #

class FixtureModel:
    """chat_stream / chat of a fake backend: every request recorded, a plain text answer to each."""

    def __init__(self) -> None:
        self.requests: list[dict] = []

    def chat_stream(self, model, messages, tools=None, think=None, options=None, **kwargs):
        self.requests.append({"messages": json.loads(json.dumps(messages, default=str)), "tools": list(tools or [])})

        async def stream():
            yield {"message": {"content": "Done."}, "done": True, "done_reason": "stop", "prompt_eval_count": 100,
                   "eval_count": 10}
        return stream()

    async def chat(self, model, messages, tools=None, think=None, options=None, **kwargs):
        self.requests.append({"messages": json.loads(json.dumps(messages, default=str)), "tools": list(tools or [])})
        return {"content": '{"ok": true, "problems": []}'}


def request_size(request: dict, estimate) -> dict[str, int]:
    """Characters and estimated tokens of one model request: system prompt, other messages, tool schemas."""
    messages = request["messages"]
    system = str(messages[0].get("content") or "") if messages and messages[0].get("role") == "system" else ""
    rest = json.dumps(messages[1:] if system else messages, ensure_ascii=False)
    tools = json.dumps(request["tools"], ensure_ascii=False) if request["tools"] else ""
    size = {"system_tokens": estimate(system), "messages_tokens": estimate(rest), "tools_tokens": estimate(tools),
            "tools": len(request["tools"]), "chars": len(system) + len(rest) + len(tools)}
    size["total_tokens"] = size["system_tokens"] + size["messages_tokens"] + size["tools_tokens"]
    return size


def turn_size(requests: list[dict], estimate) -> dict[str, int]:
    """The first request of a turn in detail, and the whole turn: how many requests, how many tokens sent."""
    if not requests:
        return {"requests": 0}
    sizes = [request_size(request, estimate) for request in requests]
    return {**{f"first.{key}": value for key, value in sizes[0].items()}, "requests": len(sizes),
            "turn_tokens": sum(size["total_tokens"] for size in sizes)}


def _fake_services(services, model) -> list[tuple]:
    """Fake model, memory, location and permissions; returns the holder of the hot tool set the selector offers."""
    from types import SimpleNamespace

    from engine.llm.catalogue.model_registry import ModelInfo

    info = ModelInfo(name=FIXTURE_MODEL, capabilities=["tools"], context_length=32768, parameter_size="8.0B")

    async def get_model(name):
        return info if name == FIXTURE_MODEL else None

    async def models(*args, **kwargs):
        return [info]

    async def nothing(*args, **kwargs):
        return []

    async def options_for(*args, **kwargs):
        return {"num_ctx": 32768}

    async def location():
        return SimpleNamespace(short=lambda: "")

    async def title(*args, **kwargs):
        return "Title"

    async def allow(*args, **kwargs):
        return True

    hot: list[tuple] = [()]

    async def select(*args, **kwargs):
        return [tool for tool in (services.tools.get(name) for name in hot[0]) if tool is not None]

    services.models.get = get_model
    services.models.list_models = models
    services.long_term_memory.search = nothing
    services.memory_planner.options_for = options_for
    services.tool_selector.select = select
    services.location.current = location
    services.title_generator.generate = title
    services.settings.memory.auto_extract = False
    services.settings.agent.python_executable = sys.executable
    services.recall = None
    services.skills = None
    services.ollama.chat_stream = model.chat_stream
    services.ollama.chat = model.chat
    services.ollama.embed = nothing
    services.permissions.request = allow
    return hot


def _project(folder: Path) -> Path:
    project = folder / "slugproject"
    (project / "slugkit").mkdir(parents=True)
    (project / "tests").mkdir()
    (project / "CarlEgid.md").write_text("# Slug project\n\n- Run the tests with pytest.\n", encoding="utf-8")
    (project / "slugkit" / "__init__.py").write_text(SLUGKIT, encoding="utf-8")
    (project / "tests" / "test_slug.py").write_text(SLUG_TESTS, encoding="utf-8")
    return project


async def _drain(stream) -> list[dict]:
    events = []
    async for sse in stream:
        events.append(json.loads(sse[6:]))
    return events


def fixture_turns(folder: Path) -> dict[str, dict[str, int]]:
    """The fixture turns in `folder` (a fresh temporary folder; this process's settings and HOME point inside it)."""
    os.environ["HOME"] = str(folder / "home")
    (folder / "home").mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("CARLEGID_PROGRAM_AUTODETECT", "0")
    os.environ["CARLEGID_REPO_INDEX_DIR"] = str(folder / "repo_index")
    from tests.support import network_guard

    network_guard.install()
    import tests.conftest as test_setup                # the suite's isolated settings (no real data, Ollama stopped)

    (folder / "carlegid").mkdir(parents=True, exist_ok=True)
    os.environ["CARLEGID_CONFIG"] = str(test_setup.write_isolated_config(folder / "carlegid"))
    from engine.core import settings as settings_module
    from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
    from engine.agents.specialists.specialist_runner import run_specialist_outcome
    from engine.agents.tool_choice.tool_selector import CODING_TOOLS, CORE_TOOLS
    from engine.app.container import build_services
    from engine.llm.context.context_builder import estimate_text_tokens
    from engine.tools.framework.base import ToolContext

    settings_module.get_settings.cache_clear()
    settings = settings_module.get_settings()
    settings.ensure_directories()
    services = build_services(settings)
    test_setup._offline_model_queries(services.ollama)
    model = FixtureModel()
    hot = _fake_services(services, model)
    runner = ChatRunner(services)
    results: dict[str, dict[str, int]] = {}

    def turn(name, message, tools, project=None, verification="off"):
        hot[0] = tools
        cid = services.conversations.create_conversation(model=FIXTURE_MODEL)["id"]
        if project is not None:
            services.conversations.update_conversation(cid, code_folder=str(project))
        start = len(model.requests)
        asyncio.run(_drain(runner.stream_turn(ChatTurnRequest(conversation_id=cid, message=message, model=FIXTURE_MODEL,
                                                              language="en", verification=verification))))
        results[name] = turn_size(model.requests[start:], estimate_text_tokens)

    turn("conversation", CONVERSATION_MESSAGE, CORE_TOOLS)
    turn("coding", CODING_MESSAGE, CODING_TOOLS, project=_project(folder), verification="standard")

    async def emit(event):
        return None

    for agent, task in DELEGATIONS:
        cid = services.conversations.create_conversation(model=FIXTURE_MODEL)["id"]
        context = ToolContext(conversation_id=cid, model_name=FIXTURE_MODEL, services=services, emit=emit)
        start = len(model.requests)
        asyncio.run(run_specialist_outcome(agent, task, context))
        results[f"deleg_{agent}"] = turn_size(model.requests[start:], estimate_text_tokens)
    services.database.close()
    results["_network_attempts"] = {"count": len(network_guard.STATE.violations)}
    return results


PROMPT_PARTS = {"first.system_tokens": "system", "first.messages_tokens": "messages", "first.tools_tokens": "tools",
                "first.total_tokens": "first", "turn_tokens": "turn"}


def prompt_metrics(turns: dict[str, dict[str, int]]) -> dict[str, int]:
    """
    The compared numbers of the fixture turns, in tokens: the first request by part (system / messages / tools) and in
    all (first), and the whole turn (turn).
    """
    metrics = {}
    for name, size in turns.items():
        if name.startswith("_"):
            continue
        for key, label in PROMPT_PARTS.items():
            if key in size:
                metrics[f"prompt.{name}.{label}"] = size[key]
    return metrics


# --------------------------------------------------------------------------- #
# Times (fresh subprocesses)
# --------------------------------------------------------------------------- #

IMPORT_CODE = ("import time, sys; sys.path.insert(0, {root!r}); t = time.perf_counter(); import engine.app.main; "
               "print(time.perf_counter() - t)")
LOAD_CODE = ("import json, resource, sys; sys.path.insert(0, {root!r}); import engine.app.main; "
             "print(json.dumps({{'modules': sum(n.startswith('engine.') for n in sys.modules), "
             "'rss_mb': resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024}}))")


def _child(args: list[str], env: dict | None = None, timeout: float = 600) -> str:
    done = subprocess.run([sys.executable, *args], cwd=ROOT, capture_output=True, text=True, timeout=timeout,
                          env={**os.environ, **(env or {})})
    if done.returncode != 0:
        raise RuntimeError(f"{' '.join(args[:3])} failed:\n{done.stderr[-2000:]}")
    return done.stdout.strip().splitlines()[-1]


def start_once(folder: Path) -> float:
    """Child side of the start time: isolated settings in `folder`, then create_app() + build_services()."""
    os.environ["HOME"] = str(folder / "home")
    (folder / "home").mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("CARLEGID_PROGRAM_AUTODETECT", "0")
    from tests.support import network_guard

    network_guard.install()
    import tests.conftest as test_setup

    config = folder / "carlegid" / "settings.yaml"
    if not config.exists():
        config.parent.mkdir(parents=True, exist_ok=True)
        config = test_setup.write_isolated_config(folder / "carlegid")
    os.environ["CARLEGID_CONFIG"] = str(config)
    started = time.perf_counter()
    from engine.core import settings as settings_module
    from engine.app.container import build_services
    from engine.app.main import create_app

    settings_module.get_settings.cache_clear()
    settings = settings_module.get_settings()
    settings.ensure_directories()
    create_app()
    services = build_services(settings)
    seconds = time.perf_counter() - started
    services.database.close()
    return seconds


def load_metrics(folder: Path) -> dict[str, float]:
    """Engine modules and peak RSS after `import engine.app.main` and after a start (one fresh process each)."""
    metrics = {}
    if os.name != "posix":                         # resource.getrusage: POSIX only
        return metrics
    imported = json.loads(_child(["-c", LOAD_CODE.format(root=str(ROOT))]))
    started = json.loads(_child([__file__, "--child", "load", str(folder / "start")]))
    for stage, values in (("import", imported), ("start", started)):
        metrics[f"load.{stage}_modules"] = values["modules"]
        metrics[f"load.{stage}_rss_mb"] = round(values["rss_mb"], 1)
    return metrics


def micro_metrics(repeat: int) -> dict[str, float]:
    """bench/engine_micro medians as micro.<case>_s (a fresh process: nothing of this one's caches)."""
    found = json.loads(_child(["-m", "bench.engine_micro", "--repeat", str(repeat)]))
    return {f"micro.{name}_s": seconds for name, seconds in found.items()}


def time_metrics(repeat: int, folder: Path) -> dict[str, float]:
    """Median import and start seconds over `repeat` fresh processes; the first start (new database) apart."""
    imports = [float(_child(["-c", IMPORT_CODE.format(root=str(ROOT))])) for _ in range(repeat)]
    start_dir = folder / "start"
    first = float(_child([__file__, "--child", "start", str(start_dir)]))
    starts = [float(_child([__file__, "--child", "start", str(start_dir)])) for _ in range(repeat)]
    return {"time.import_s": round(statistics.median(imports), 3), "time.start_s": round(statistics.median(starts), 3),
            "time.first_start_s": round(first, 3)}


def suite_metrics(suites: dict[str, list[str]]) -> dict[str, float]:
    """Wall seconds of each targeted suite (pytest -q, one process each); a failing suite is recorded as such."""
    metrics = {}
    for name, paths in suites.items():
        started = time.perf_counter()
        done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *paths], cwd=ROOT,
                              capture_output=True, text=True)
        metrics[f"suite.{name}_s"] = round(time.perf_counter() - started, 2)
        metrics[f"suite.{name}_failed"] = int(done.returncode != 0)
    return metrics


# --------------------------------------------------------------------------- #
# Record and comparison
# --------------------------------------------------------------------------- #

def git_commit(root: Path = ROOT) -> str:
    """The short commit of the checkout, with "-dirty" when the working tree has uncommitted changes."""
    def git(*args) -> str:
        return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True).stdout.strip()

    commit = git("rev-parse", "--short=12", "HEAD") or "unknown"
    return commit + ("-dirty" if git("status", "--porcelain", "--untracked-files=no") else "")


def fingerprint() -> dict[str, object]:
    return {"python": platform.python_version(), "system": platform.system(), "machine": platform.machine(),
            "cpus": os.cpu_count(), "processor": platform.processor() or platform.machine()}


def limits_for(metric: str) -> tuple[str, Limits]:
    if metric.startswith("micro."):
        return TIME, MICRO_LIMITS
    if metric.startswith("load."):
        return RESOURCE, LOAD_LIMITS
    if metric.startswith("suite."):
        return TIME, SUITE_LIMITS
    if metric.startswith("time."):
        return TIME, TIME_LIMITS
    return RESOURCE, TOKEN_LIMITS


def compare(base: dict, current: dict) -> list[dict]:
    """bench_gate rows for every metric of either record (a failing suite is a regression whatever its time)."""
    rows = []
    names = list(current["metrics"]) + [name for name in base["metrics"] if name not in current["metrics"]]
    for name in names:
        before, after = base["metrics"].get(name), current["metrics"].get(name)
        if name.endswith("_failed"):
            row = compare_metric(name, TIME, before, after, Limits(regression_pct=0, time_floor_s=0))
        else:
            kind, limits = limits_for(name)
            row = compare_metric(name, kind, before, after, limits)
        rows.append(row)
    return rows


def previous_record(out_dir: Path, commit: str, baseline: str | None = None) -> dict | None:
    """The record to compare with: --baseline (a commit prefix), else the latest one of another commit."""
    records = []
    for path in sorted(out_dir.glob("*.json")) if out_dir.is_dir() else []:
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(record, dict) and isinstance(record.get("metrics"), dict):
            records.append(record)
    if baseline:
        found = [r for r in records if str(r.get("commit", "")).startswith(baseline)]
        return max(found, key=lambda r: r.get("recorded_at", ""), default=None)
    others = [r for r in records if r.get("commit") != commit]
    return max(others, key=lambda r: r.get("recorded_at", ""), default=None)


def measure(repeat: int = REPEAT, suites: bool = False) -> dict:
    """One record of this checkout (child processes for the fixture turns and the times; a temporary folder)."""
    current = _schema_module().current_tokens()
    # The fixture's paths appear in its prompts: a short folder of a fixed length (as the test suite's tmp_path) keeps
    # the token numbers independent of this machine's TMPDIR
    short = Path("/tmp")
    base = str(short) if os.name == "posix" and short.is_dir() and os.access(short, os.W_OK) else None
    with tempfile.TemporaryDirectory(prefix="carlegid-structural-", dir=base) as tmp:
        folder = Path(tmp)
        turns = json.loads(_child([__file__, "--child", "fixtures", str(folder / "fixtures")]))
        times = time_metrics(repeat, folder)
        loads = load_metrics(folder)
    metrics = {**schema_metrics(current), **prompt_metrics(turns), **times, **loads, **micro_metrics(repeat)}
    if suites:
        metrics.update(suite_metrics(SUITES))
    return {"commit": git_commit(), "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "repeat": repeat, "suites": suites, "fingerprint": fingerprint(), "metrics": metrics,
            "fixture_turns": turns, "schema_sets": current["sets"]}


def save(record: dict, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{record['commit']}.json"
    path.write_text(json.dumps(record, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def report(record: dict, base: dict | None) -> tuple[str, list[dict]]:
    if base is None:
        lines = [f"structural measurement of {record['commit']} (no earlier record to compare with)"]
        lines += [f"  {name:<52} {value}" for name, value in record["metrics"].items()]
        return "\n".join(lines), []
    rows = compare(base, record)
    title = f"structural measurement: {base['commit']} -> {record['commit']}"
    if base.get("fingerprint") != record.get("fingerprint"):
        title += "\n(different machine or Python: the times are not comparable)"
    return format_rows(rows, title), rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--repeat", type=int, default=REPEAT, help="fresh processes per time metric (median)")
    parser.add_argument("--suites", action="store_true", help="also time the targeted test suites")
    parser.add_argument("--out-dir", default=str(OUT_DIR), help="folder of the records (default data/bench/structural)")
    parser.add_argument("--baseline", help="compare with this recorded commit (default: the latest other record)")
    parser.add_argument("--no-save", action="store_true", help="print the comparison, write nothing")
    parser.add_argument("--gate", action="store_true", help="exit code 1 when a metric regressed")
    parser.add_argument("--gate-resources", action="store_true",
                        help="exit code 1 when a size metric regressed (tokens, modules, RSS); times only reported")
    parser.add_argument("--child", nargs=2, metavar=("PART", "FOLDER"), help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.child:
        part, folder = args.child[0], Path(args.child[1])
        folder.mkdir(parents=True, exist_ok=True)
        if part == "fixtures":
            print(json.dumps(fixture_turns(folder)))
        elif part == "load":                      # a start, then what it loaded (modules, peak RSS)
            import resource

            start_once(folder)
            print(json.dumps({"modules": sum(name.startswith("engine.") for name in sys.modules),
                              "rss_mb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024}))
        else:
            print(start_once(folder))
        return 0
    out_dir = Path(args.out_dir)
    record = measure(max(args.repeat, 1), args.suites)
    base = previous_record(out_dir, record["commit"], args.baseline)
    text, rows = report(record, base)
    print(text)
    if not args.no_save:
        print(f"saved {save(record, out_dir)}")
    if args.gate_resources:
        rows = [row for row in rows if row["kind"] == RESOURCE]
    return gate_code(rows) if args.gate or args.gate_resources else 0


if __name__ == "__main__":
    raise SystemExit(main())
