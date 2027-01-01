"""
Scripted live checks of the coding agent on a STAGING engine (own ports 8783 / 8785, a fresh data folder in the scratch
area, CARLEGID_STAGING=1, channels off), with an installed model. Three checks, one per command:

    recipe      T34: `carlegid doctor` against staging (and --project), then `carlegid run --recipe` on a scratch
                copy of a real project (CarlEgid's own CLI input module, with one bug put in) with a CarlEgid recipe
                and with a hand-written goose recipe: the edit, the test result, the exit code, what was reported
    no-work     Q8: two delegations: a task the sub-agent cannot do (its read is denied, the file does not exist) and
                a control task that reads a real file; the delegation outcome header and the main answer
    commits     F115b: integrations.forge.verified_commits off / warn / require (one staging engine each) on a
                throwaway repository with one failing test: (a) fix + tests + commit, (b) fix + tests, a file
                touched by this script, then commit; plus the read-only forge sign-in detection (no push, no PR)

    flock <staging.lock> flock <gpu.lock> ~/miniforge3/envs/chatbot_llm/bin/python -u \
        scripts/bench/coding_agent_staging.py recipe|no-work|commits --stage <scratch folder> [--model qwen3.5:4b]

Never writes into data/, never uses the live ports. It does not start while a chat is in progress on the live
CarlEgid (the check of scripts/training/lora_backend_bench.py) and asks nothing more once one starts. It waits (at most
--wait-foreign-s) while another program holds a model in the shared Ollama, so it never evicts someone's model in
use. A turn or a recipe run is stopped (as the Stop button / Ctrl+C) as soon as a chat starts on the live CarlEgid.
Exit code 2 when it could not start. The result is a JSON file in the stage folder, written also when the run is cut
short (`timeout`, an error): what was measured until then, with "complete": false.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterator

PROJECT_DIR = Path(__file__).resolve().parents[2]
CLI_DIR = PROJECT_DIR / "integrations" / "cli"
for folder in (PROJECT_DIR, PROJECT_DIR / "scripts" / "evolve", PROJECT_DIR / "scripts" / "training", CLI_DIR):
    sys.path.insert(0, str(folder))

from carlegid_cli.client import EngineClient  # noqa: E402
from coding_agent_staging_cases import (AGENT_PYTHON, BUG, CARLEGID_RECIPE, GOOSE_RECIPE,  # noqa: E402,F401
                                        git_out, pytest_result, scratch_project)

ENGINE_PORT, INTERFACE_PORT = 8783, 8785                 # owner-approved staging ports (8784 may be taken)
ENGINE_PYTHON = Path.home() / "miniforge3" / "envs" / "chatbot_llm" / "bin" / "python"
OLLAMA = "http://127.0.0.1:11434"
EMBEDDERS = ("bge-m3", "nomic-embed-text")
START_TIMEOUT_S = 240
OVERLAY = {
    "agent": {"trace": "always", "python_executable": str(AGENT_PYTHON)},
    "router": {"enabled": False},
    "llamacpp": {"models": []},
    "residency": {"external_wait_s": 0, "warm_up_default_model": False},
    "server": {"artifacts_port": 0, "account_required": False, "https": False},
}
TURN_CAP_S = 420                                          # one scripted turn at most (stopped as the Stop button)
WATCH_S = 10                                              # how often a running turn looks for a live chat
log = (lambda text: print(f"[{datetime.now():%H:%M:%S}] {text}", flush=True))


# --------------------------------------------------------------------------- #
# Guards: the live CarlEgid's chats and the shared Ollama
# --------------------------------------------------------------------------- #

def chats_active() -> list:
    from lora_backend_bench import chats_active as live_chats

    return live_chats()


def foreign_models(mine: str) -> list[str]:
    """Models another program holds in the shared Ollama (the run's own model and the embedders excluded)."""
    try:
        with urllib.request.urlopen(f"{OLLAMA}/api/ps", timeout=5) as response:
            loaded = json.loads(response.read() or b"{}").get("models") or []
    except (OSError, ValueError):
        return []
    return [m["name"] for m in loaded if m.get("name") != mine and not m.get("name", "").startswith(EMBEDDERS)]


def wait_for_free_gpu(model: str, wait_s: float) -> str:
    """"" when the run may use the GPU now; else why not (after waiting at most wait_s)."""
    deadline = time.monotonic() + wait_s
    while True:
        if chats_active():
            return "a chat is in progress on CarlEgid"
        others = foreign_models(model)
        if not others:
            return ""
        if time.monotonic() >= deadline:
            return f"another program holds {', '.join(others)} in Ollama"
        log(f"waiting: another program holds {', '.join(others)} in Ollama")
        time.sleep(30)


# --------------------------------------------------------------------------- #
# The staging engine
# --------------------------------------------------------------------------- #

def _port_open(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.5)
        return probe.connect_ex(("127.0.0.1", port)) == 0


@contextmanager
def staging_engine(stage: Path, name: str, overlay: dict,
                   cache: Path | None = None) -> Iterator[tuple[EngineClient, Path, float]]:
    """A staging engine on 8783 with a fresh data folder: (client, its folder, start seconds); always stopped.
    cache: a folder of computed vectors, put in the data folder before the start (the engine reads them while starting)."""
    import yaml
    from engine.core.settings import load_raw_config, merge_config
    from evolve_harness_search import staging_config

    if _port_open(ENGINE_PORT):
        raise RuntimeError(f"port {ENGINE_PORT} is in use: another staging engine runs")
    folder = stage / f"{name}_{datetime.now():%H%M%S}"
    data_dir = folder / "data"
    data_dir.mkdir(parents=True)
    if cache is not None and cache.is_dir():
        shutil.copytree(cache, data_dir / "cache")
    config = staging_config(load_raw_config(PROJECT_DIR / "config" / "settings.yaml"), merge_config(OVERLAY, overlay),
                            ENGINE_PORT, INTERFACE_PORT, data_dir)
    config_file = folder / "settings.yaml"
    config_file.write_text(yaml.safe_dump(config, sort_keys=False, allow_unicode=True), encoding="utf-8")
    env = {**os.environ, "CARLEGID_CONFIG": str(config_file), "CARLEGID_LOCAL_CONFIG": str(folder / "none.yaml"),
           "CARLEGID_STAGING": "1"}
    out = (folder / "engine.out").open("ab")
    started = time.monotonic()
    engine = subprocess.Popen([str(ENGINE_PYTHON), "-m", "engine.main"], cwd=PROJECT_DIR, env=env, stdout=out,
                              stderr=subprocess.STDOUT)
    try:
        client = EngineClient(f"http://127.0.0.1:{ENGINE_PORT}", None, timeout=60)
        while True:
            if engine.poll() is not None:
                raise RuntimeError(f"the staging engine exited ({engine.returncode}); see {folder / 'engine.out'}")
            try:
                client.get("/api/health")
                break
            except Exception:
                if time.monotonic() - started > START_TIMEOUT_S:
                    raise RuntimeError(f"the staging engine did not answer; see {folder / 'engine.out'}") from None
                time.sleep(1)
        seconds = round(time.monotonic() - started, 1)
        log(f"staging engine {name} ready in {seconds} s ({folder})")
        yield client, folder, seconds
    finally:
        engine.send_signal(signal.SIGTERM)
        try:
            engine.wait(timeout=30)
        except subprocess.TimeoutExpired:
            engine.kill()
        out.close()
        log(f"staging engine {name} stopped")


# --------------------------------------------------------------------------- #
# One scripted chat turn
# --------------------------------------------------------------------------- #

def turn(client: EngineClient, conversation_id: str, model: str, message: str,
         decide: Callable[[str, dict], str], cap_s: float = TURN_CAP_S, answer_chars: int = 1500,
         options: dict | None = None) -> dict:
    """One message; permissions answered by decide(tool, arguments); stopped past cap_s or when a live chat starts.
    answer_chars: how much of the answer's end is kept; options: other fields of the request (language, seed...)."""
    import threading

    body = {"conversation_id": conversation_id, "message": message, "attachment_ids": [], "model": model,
            "think": False, "language": "en", "computer_access": True, "full_access": False, "plan_mode": False,
            "regenerate": False, "edit_message_id": None, **(options or {})}
    answer, calls, results, asked, errors, statuses = [], [], [], [], [], []
    started = time.monotonic()
    finished, stopped = threading.Event(), []

    def watch() -> None:                                  # the Stop button at the cap, or when the GPU is wanted
        while not finished.wait(WATCH_S):
            if time.monotonic() - started >= cap_s:
                stopped.append("time cap")
            elif chats_active():
                stopped.append("a chat started on CarlEgid")
            else:
                continue
            client.stop(conversation_id)
            return

    threading.Thread(target=watch, daemon=True).start()
    for event in client.stream_chat(body):
        kind = event.get("type")
        if kind == "token":
            answer.append(event.get("text") or "")
        elif kind == "tool_call":
            calls.append({"name": event.get("name"), "arguments": event.get("arguments")})
        elif kind == "tool_result":
            results.append({"name": event.get("name"), "ok": event.get("ok"), "output": str(event.get("output"))[:1500]})
        elif kind == "status":
            statuses.append(str(event.get("text"))[:300])
        elif kind == "error":
            errors.append(str(event.get("text") or event)[:300])
        elif kind == "permission_request" and event.get("request_id"):
            tool = str(event.get("tool") or "")
            decision = decide(tool, event.get("arguments") or {})
            asked.append({"tool": tool, "decision": decision})
            client.resolve_permission(event["request_id"], decision)
    finished.set()
    wall = time.monotonic() - started
    return {"wall_s": round(wall, 1), "stopped": stopped[0] if stopped else "", "answer": "".join(answer)[-answer_chars:],
            "tool_calls": calls, "tool_results": results, "permissions": asked, "errors": errors, "statuses": statuses}


def inside(project: Path) -> Callable[[str, dict], str]:
    """Allow once what acts inside the project (or names no path); deny the rest, and any command naming a path
    outside it, sudo or a recursive delete."""
    def decide(tool: str, arguments: dict) -> str:
        paths = [str(v) for k, v in arguments.items() if k in ("path", "file", "file_path", "repo", "folder", "cwd")
                 and isinstance(v, str)]
        command = str(arguments.get("command") or arguments.get("code") or "")
        paths += [word for word in command.replace("'", " ").replace('"', " ").split() if word.startswith("/")]
        outside = [p for p in paths if p.startswith("/") and not Path(p).resolve().is_relative_to(project)
                   and not p.startswith(("/usr/bin/", "/bin/", "/dev/null"))]
        risky = any(word in command for word in ("sudo", "rm -rf", "rm -r ", "git push", "gh pr"))
        return "deny" if outside or risky else "allow_once"
    return decide


def new_chat(client: EngineClient, model: str, project: Path | None) -> str:
    conversation = client.create_conversation(model=model)
    if project is not None:
        client.set_code_folder(conversation["id"], str(project))
    return conversation["id"]


# --------------------------------------------------------------------------- #
# T34: doctor and recipes
# --------------------------------------------------------------------------- #


def cli(args: list[str], folder: Path, timeout_s: float) -> dict:
    env = {**os.environ, "CARLEGID_CLI_CONFIG": str(folder / "cli.json"),
           "CARLEGID_CONFIG": str(folder / "settings.yaml"), "CARLEGID_LOCAL_CONFIG": str(folder / "none.yaml")}
    started, stopped = time.monotonic(), ""
    process = subprocess.Popen([str(ENGINE_PYTHON), "-m", "carlegid_cli", *args, "--engine",
                                f"http://127.0.0.1:{ENGINE_PORT}"], cwd=CLI_DIR, env=env, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True)
    while True:
        try:
            out, err = process.communicate(timeout=WATCH_S)
            break
        except subprocess.TimeoutExpired:
            if time.monotonic() - started >= timeout_s:
                stopped = "time cap"
            elif chats_active():
                stopped = "a chat started on CarlEgid"
            else:
                continue
            process.send_signal(signal.SIGINT)            # the CLI stops the engine's run, as Ctrl+C does
            try:
                out, err = process.communicate(timeout=30)
            except subprocess.TimeoutExpired:
                process.kill()
                out, err = process.communicate()
            break
    return {"exit_code": process.returncode, "seconds": round(time.monotonic() - started, 1), "stopped": stopped,
            "stdout": out or "", "stderr": (err or "")[-2000:]}


def recipe_events(stdout: str) -> dict:
    """What a --json recipe run printed: status lines, tool calls, the recipe_result, errors."""
    events = []
    for line in stdout.splitlines():
        try:
            events.append(json.loads(line))
        except ValueError:
            continue
    return {"statuses": [str(e.get("text")) for e in events if e.get("type") == "status"],
            "tool_calls": [e.get("name") for e in events if e.get("type") == "tool_call"],
            "errors": [str(e.get("text")) for e in events if e.get("type") == "error"],
            "result": next((e for e in events if e.get("type") == "recipe_result"), None)}


def check_recipe(args, result: dict) -> dict:
    stage, model = Path(args.stage), args.model
    with staging_engine(stage, "t34", {}) as (client, folder, seconds):
        result["engine_start_s"] = seconds
        project = scratch_project(folder / "project")
        doctor = cli(["doctor"], folder, 180)
        doctor_project = cli(["doctor", "--project", str(project)], folder, 180)
        result["doctor"] = {"exit_code": doctor["exit_code"], "seconds": doctor["seconds"], "text": doctor["stdout"]}
        result["doctor_project"] = {"exit_code": doctor_project["exit_code"], "seconds": doctor_project["seconds"],
                                    "text": doctor_project["stdout"]}
        log(f"doctor: exit {doctor['exit_code']}, with --project exit {doctor_project['exit_code']}")
        if args.doctor_only:
            return result
        why = wait_for_free_gpu(model, args.wait_foreign_s)
        if why:
            result["recipes"] = f"not run: {why}"
            return result
        result["before"] = pytest_result(project)
        runs = result["recipes"] = {}                     # filled run by run: kept if the run is cut short
        for name, text, extra in (("carlegid", CARLEGID_RECIPE, ["--model", model]),
                                  ("goose", GOOSE_RECIPE.replace("{model}", model), [])):
            if chats_active():
                runs[name] = "not run: a chat started on CarlEgid"
                break
            subprocess.run(["git", "checkout", "-q", "--", "."], cwd=project, check=True)
            recipe_file = folder / f"{name}_recipe.yaml"
            recipe_file.write_text(text, encoding="utf-8")
            log(f"recipe run: {name}")
            run = cli(["run", "--recipe", str(recipe_file), "--params", "test_name=test_params_are_split_and_trimmed",
                       "--project", str(project), "--yes", "--json", *extra], folder, args.recipe_cap_s)
            events = recipe_events(run["stdout"])
            runs[name] = {"exit_code": run["exit_code"], "seconds": run["seconds"], "stopped": run["stopped"],
                          "stderr": run["stderr"][-600:],
                          "diff_files": git_out(project, "diff", "--name-only").splitlines(),
                          "diff": git_out(project, "diff")[:2500], "tests_after": pytest_result(project), **events}
            log(f"  exit {run['exit_code']} in {run['seconds']} s, files {runs[name]['diff_files']}, "
                f"tests {runs[name]['tests_after']['tail']}")
    return result


# --------------------------------------------------------------------------- #
# Q8: a delegated run with nothing to show
# --------------------------------------------------------------------------- #

NOTES = ("Meeting notes, 3 March.\nThe build moves from Jenkins to GitHub Actions in April.\n"
         "The test suite takes 14 minutes; the goal is under 5.\nOwner of the migration: the platform team.\n")


def delegation_view(chat: dict) -> list[dict]:
    """Every delegate_task result of the chat: its outcome header line(s)."""
    rows = []
    for message in chat.get("messages") or []:
        if message.get("role") == "tool" and str(message.get("tool_name") or "").startswith("delegate"):
            content = str(message.get("content") or "")
            rows.append({"header": "\n".join(line for line in content.splitlines()[:4]
                                             if line.startswith(("[Delegation outcome]", "Problems:", "Not verified:",
                                                                 "Do NOT")))[:900],
                         "ok": message.get("tool_ok"), "chars": len(content)})
    return rows


def check_no_work(args, result: dict) -> dict:
    stage, model = Path(args.stage), args.model
    with staging_engine(stage, "q8", {}) as (client, folder, seconds):
        result["engine_start_s"] = seconds
        project = folder / "project"
        project.mkdir()
        (project / "notes.txt").write_text(NOTES, encoding="utf-8")
        why = wait_for_free_gpu(model, args.wait_foreign_s)
        if why:
            result["turns"] = f"not run: {why}"
            return result
        cases = (("A_cannot", "Delegate this task to one of your helper agents with delegate_task, do not do it "
                              "yourself: read the file /nonexistent/report.txt and summarise it."),
                 ("B_control", f"Delegate this task to one of your helper agents with delegate_task, do not do it "
                               f"yourself: read the file {project / 'notes.txt'} and summarise it in three bullet "
                               f"points."))
        turns = result["turns"] = []                      # filled turn by turn: kept if the run is cut short
        for name, message in cases:
            if chats_active():
                turns.append({"name": name, "skipped": "a chat started on CarlEgid"})
                break
            log(f"turn {name}")
            conversation_id = new_chat(client, model, project)
            row = {"name": name, "message": message, **turn(client, conversation_id, model, message, inside(project))}
            row["delegations"] = delegation_view(client.get_conversation(conversation_id))
            row["trace_events"] = trace_kinds(folder / "data", conversation_id)
            turns.append(row)
            log(f"  {row['wall_s']} s, calls {[c['name'] for c in row['tool_calls']]}, "
                f"outcome {[d['header'][:160] for d in row['delegations']]}")
    return result


def trace_kinds(data_dir: Path, conversation_id: str) -> list[str]:
    """The event kinds of the chat's traces that concern delegation and acceptance."""
    kinds = []
    for path in sorted(data_dir.rglob(f"traces/{conversation_id}/*.jsonl")):
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                record = json.loads(line)
            except ValueError:
                continue
            kind = str(record.get("kind") or record.get("type") or "")
            if any(word in kind for word in ("deleg", "accept", "specialist", "outcome")):
                kinds.append(kind)
    return kinds


# --------------------------------------------------------------------------- #
# F115b: verified commits off / warn / require
# --------------------------------------------------------------------------- #

FIX = ("The test test_params_are_split_and_trimmed in tests/test_inputs.py fails. Fix the bug in "
       "carlegid_cli/inputs.py (do not change the tests) and run the tests with run_tests.")
COMMIT_A = FIX + " When they pass, commit the fix with git_commit (add_all true, message 'fix: trim recipe parameter keys')."
COMMIT_B1 = FIX + " Do not commit yet."
COMMIT_B2 = "Now commit the changes with git_commit (add_all true, message 'fix: trim recipe parameter keys')."
TOUCHED = "# checked by hand\n"
ARM_MIN_S = 420                                           # an arm (three turns) is started only with this much left


def commit_outcome(row: dict) -> dict:
    """What the commit tools answered in a turn: refused, committed with a NOT VERIFIED note, committed clean."""
    commits = [r for r in row["tool_results"] if r["name"] in ("git_commit", "git_commit_changes")]
    return {"commit_calls": len(commits),
            "refused": sum("COMMIT REFUSED" in r["output"] for r in commits),
            "not_verified_notes": sum("NOT VERIFIED" in r["output"] for r in commits),
            "test_runs": sum(c["name"] == "run_tests" for c in row["tool_calls"]),
            "steps": len(row["tool_calls"])}


def check_commits(args, result: dict) -> dict:
    stage, model = Path(args.stage), args.model
    result["arms"] = {}
    why = wait_for_free_gpu(model, args.wait_foreign_s)
    if why:
        result["arms"] = f"not run: {why}"
        return result
    deadline = time.monotonic() + args.budget_s
    for mode in args.modes.split(","):
        if deadline - time.monotonic() < ARM_MIN_S:
            result["arms"][mode] = "not run: the time budget is used up"
            break
        if chats_active():
            result["arms"][mode] = "not run: a chat started on CarlEgid"
            break
        overlay = {"integrations": {"forge": {"verified_commits": mode}}}
        with staging_engine(stage, f"f115b_{mode}", overlay) as (client, folder, seconds):
            arm: dict = {"engine_start_s": seconds}
            result["arms"][mode] = arm                    # filled part by part: kept if the run is cut short
            # (a) fix + tests + commit in one turn
            project = scratch_project(folder / "repo_a", remote="https://github.com/example/throwaway.git")
            chat = new_chat(client, model, project)
            log(f"{mode} (a)")
            row = turn(client, chat, model, COMMIT_A, inside(project))
            arm["a"] = {"wall_s": row["wall_s"], **commit_outcome(row), "commits": int(git_out(project, "rev-list", "--count", "HEAD")) - 1,
                        "tests_after": pytest_result(project), "tool_calls": [c["name"] for c in row["tool_calls"]],
                        "commit_outputs": [r["output"][:400] for r in row["tool_results"] if r["name"].startswith("git_commit")],
                        "answer": row["answer"][-500:]}
            if mode == args.modes.split(",")[0]:
                arm["forge_detection"] = client.get(f"/api/conversations/{chat}/git").get("forge"), \
                    client.get(f"/api/conversations/{chat}/git").get("authenticated")
            log(f"  {arm['a']['wall_s']} s, commits {arm['a']['commits']}, refused {arm['a']['refused']}, "
                f"notes {arm['a']['not_verified_notes']}")
            if chats_active():
                arm["b"] = "not run: a chat started on CarlEgid"
                result["arms"][mode] = arm
                break
            # (b) fix + tests, then a file changed by this script, then commit
            project = scratch_project(folder / "repo_b")
            chat = new_chat(client, model, project)
            log(f"{mode} (b)")
            first = turn(client, chat, model, COMMIT_B1, inside(project))
            module = project / "carlegid_cli" / "inputs.py"
            time.sleep(1.1)                                   # a later modification time than the test run
            module.write_text(module.read_text(encoding="utf-8") + TOUCHED, encoding="utf-8")
            second = turn(client, chat, model, COMMIT_B2, inside(project))
            arm["b"] = {"wall_s": round(first["wall_s"] + second["wall_s"], 1), "first": commit_outcome(first),
                        **commit_outcome(second), "commits": int(git_out(project, "rev-list", "--count", "HEAD")) - 1,
                        "touched_file_committed": TOUCHED.strip() in git_out(project, "show", "HEAD:carlegid_cli/inputs.py"),
                        "tool_calls_2": [c["name"] for c in second["tool_calls"]],
                        "commit_outputs": [r["output"][:400] for r in second["tool_results"] if r["name"].startswith("git_commit")],
                        "answer": second["answer"][-500:]}
            log(f"  {arm['b']['wall_s']} s, commits {arm['b']['commits']}, refused {arm['b']['refused']}, "
                f"notes {arm['b']['not_verified_notes']}")
            result["arms"][mode] = arm
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("check", choices=("recipe", "no-work", "commits"))
    parser.add_argument("--stage", required=True, help="scratch folder of the staging engines (never data/)")
    parser.add_argument("--model", default="qwen3.5:4b")
    parser.add_argument("--modes", default="off,warn,require", help="commits: the verified_commits arms")
    parser.add_argument("--budget-s", type=float, default=1500, help="commits: the arms started within this time")
    parser.add_argument("--recipe-cap-s", type=float, default=480, help="recipe: one recipe run at most")
    parser.add_argument("--doctor-only", action="store_true", help="recipe: only the doctor (no model)")
    parser.add_argument("--wait-foreign-s", type=float, default=0, help="wait while another program holds a model")
    parser.add_argument("--out", default="")
    args = parser.parse_args(argv)
    stage = Path(args.stage).resolve()
    if (PROJECT_DIR / "data") in (stage, *stage.parents) or "data" == stage.name:
        print("refused: the staging folder must not be a data/ folder")
        return 2
    if chats_active():
        print("not started: a chat is in progress on CarlEgid")
        return 2
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(3))      # `timeout`: the staging engine is stopped all the same
    stage.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    check = {"recipe": check_recipe, "no-work": check_no_work, "commits": check_commits}[args.check]
    result: dict = {"model": args.model, "complete": False}
    code = 0
    try:
        check(args, result)
        result["complete"] = True
    except RuntimeError as exc:
        print(f"not measured: {exc}")
        result["error"], code = str(exc), 2
    except SystemExit:                                    # `timeout` (SIGTERM): what was measured is written
        result["error"], code = "cut short (SIGTERM)", 3
    finally:
        result["minutes"] = round((time.monotonic() - started) / 60, 1)
        out = Path(args.out) if args.out else stage / f"{args.check}_{datetime.now():%H%M%S}.json"
        out.write_text(json.dumps(result, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
        log(f"written: {out} ({result['minutes']} min)")
    return code


if __name__ == "__main__":
    sys.exit(main())
