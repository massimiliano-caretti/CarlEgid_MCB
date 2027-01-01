"""
Trial engine-selector (scripts/trials/run_all.py, the "if time remains" block): engines.selector's live check, with
the engines this computer has (colibrì: ~/colibri/c/coli and the import of Inkling-2-Mini UD-IQ2_XXS; vLLM: the
carlegid_vllm environment on the Qwen3-1.7B folder; llama-server: the llama.cpp builds), each on its own loopback port
(colibrì 8798, vLLM 8799: never 8770-8779). Its on_when (eval/off_status.yaml), part by part:

  auto      a copy with the selector off and one with it on (Auto, no choice): the same one-line turn on the chat
            model; Auto passes when the same engine served it, the engine started in at most 1.15 x off's seconds
            + 2 s and its RSS is at most 1.05 x off's + 40 MB
  fallback  a manual colibrì choice while another program holds colibrì's port with another model: the turn goes
            on the default path with a status that says why (the turn is stopped once it is said)
  colibri   the manual colibrì choice for the local GGUF of the same file: the selector starts colibrì (after
            Ollama and llama-server left the GPU) and it answers. Attributed through the stable mapping (RT-3), never
            an exact name: colibrì serves the import as its full name (Inkling-2-Mini-UD-IQ2_XXS@colibri), so the
            records looked for are those whose requested model is the local name, or whose model is the runtime id
            GET /api/models/{model}/engine maps it to, answered by colibrì with the weights identity mapped
  vllm      a manual vLLM choice for the vLLM model: the selector starts vLLM (colibrì, which it started, stopped
            first: one GPU engine at a time) and it answers
  shutdown  the engine's shutdown stops every server it started (their processes are gone)

Pre-registered: adopt when every part passes; keep_off naming the parts that failed; not_measured when an engine is
absent here or a part could not run (said per part). The selector's calibration (on with it) waits for 600 s of free
GPU, which this trial never leaves: not measured here. Reduced: one turn per part: an indication, never a claim.
"""

from __future__ import annotations

import json
import sys
import threading
import time
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import trial_common as common  # noqa: E402
import trial_rule  # noqa: E402
import verdicts as vd  # noqa: E402

TRIAL = "engine-selector"
SWITCH = "engines.selector"
TOTAL_TIME = "engines.total_time_selector"     # RT-6: listed under this trial, judged by RT-10's GPU campaign
LATER = (TOTAL_TIME, "engines.runtime_coordinator", "engines.page_cache_warm",   # RT-6, RT-2, RT-5, RT-7, RT-8,
         "engines.adaptive_keep_alive", "engines.predict_context_growth", "engines.slot_across_swaps",   # RT-9:
         "engines.small_model_coexistence", "agent.stable_agent_prefix", "engines.native_suspend",   # RT-10 judges
         "engines.llamacpp_router", "engines.adaptive_parallel", "engines.drafter_per_task",          # them
         "engines.param_autocalibration")
TOTAL_TIME_WHY = ("RT-6's total-time selector is judged by RT-10's GPU campaign (the study's crossover measured on the "
                  "real engines), not by this trial")
HOME = Path.home()
COLI = HOME / "colibri" / "c" / "coli"
COLIBRI_IMPORT = HOME / "colibri-models" / "Inkling-2-Mini-UD-IQ2_XXS.colibri"
VLLM = HOME / "miniforge3" / "envs" / "carlegid_vllm" / "bin" / "vllm"
COLIBRI_PORT, VLLM_PORT = 8798, 8799
LOCAL = "inkling-iq2"                            # the GGUF the colibrì import names, as a local model
VLLM_ID = "qwen3-1.7b"
ONE_LINE = "Rispondi solo con la parola: pronto."
PARTS = ("auto", "fallback", "colibri", "vllm", "shutdown")
START_SLACK, START_EXTRA_S, RSS_SLACK, RSS_EXTRA_MB = 0.15, 2.0, 0.05, 40.0
BASE = ("features.disabled=[channels, automations, desktop, cameras, home, browser]",)


def available(base_model: str) -> dict[str, str]:
    """{engine: '' present | why not}: nothing is installed or downloaded."""
    gguf = ""
    try:
        gguf = str(json.loads((COLIBRI_IMPORT / "gguf.json").read_text(encoding="utf-8")).get("gguf") or "")
    except (OSError, ValueError):
        pass
    return {"colibri": "" if COLI.is_file() and gguf and Path(gguf).is_file() else
            f"colibrì or its import is absent ({COLI}, {COLIBRI_IMPORT})",
            "vllm": "" if VLLM.is_file() and (Path(base_model) / "config.json").is_file() else
            f"vLLM ({VLLM}) or the Qwen3-1.7B folder is absent"}


def on_settings(gguf: str, base_model: str) -> list[str]:
    return [*BASE, "engines.selector=true", "engines.start_timeout_s=300",
            f"llamacpp.local_models={{{LOCAL}: {{gguf: '{gguf}'}}}}",
            "remote_models.colibri.enabled=true", f"remote_models.colibri.url=http://127.0.0.1:{COLIBRI_PORT}/v1",
            f"remote_models.colibri.model_path={COLIBRI_IMPORT}",
            "remote_models.vllm.enabled=true", f"remote_models.vllm.url=http://127.0.0.1:{VLLM_PORT}/v1",
            f"remote_models.vllm.model_path={base_model}", f"remote_models.vllm.model_id={VLLM_ID}"]


def served(snapshot: dict | None, model: str, targets: tuple[str, ...] = ()) -> list[str]:
    """The engines that answered `model` (GET /api/system/metrics-live: the inference records): a record of that
    model, of a runtime id it maps to (`targets`), or one whose requested model it is (RT-3's attribution)."""
    records = ((snapshot or {}).get("inference") or {}).get("records") or []
    names = {model, *targets}
    return sorted({str(row.get("engine")) for row in records
                   if str(row.get("model") or "") in names or str(row.get("requested_model") or "") == model})


def mapping(client, model: str) -> dict[str, tuple[str, str]]:
    """The stable mapping of `model` (RT-3): {engine: (runtime id, weights identity)} of its available options."""
    try:
        rows = (client.get(f"/api/models/{model}/engine") or {}).get("options") or []
    except Exception:                                       # noqa: BLE001 - nothing known then
        return {}
    return {str(row.get("engine")): (str(row.get("target") or ""), str(row.get("weights") or "")) for row in rows
            if row.get("available")}


def attributed(snapshot: dict | None, model: str, engine: str, target: str, weights: str) -> bool:
    """A record of `engine` answering `model` as requested: its runtime id, and the weights it maps to (when known)."""
    records = ((snapshot or {}).get("inference") or {}).get("records") or []
    return any(str(row.get("engine")) == engine and not row.get("fallback")
               and (str(row.get("requested_model") or "") == model or str(row.get("model") or "") == target)
               and (not weights or not row.get("weights") or row.get("weights") == weights) for row in records)


def rss_mb(pid: int | None) -> float | None:
    try:
        for line in Path(f"/proc/{pid}/status").read_text(encoding="utf-8").splitlines():
            if line.startswith("VmRSS:"):
                return round(int(line.split()[1]) / 1024, 1)
    except (OSError, ValueError, IndexError):
        return None
    return None


def alive(pid: int | None) -> bool:
    return bool(pid) and Path(f"/proc/{pid}").exists()


def auto_part(off: dict, on: dict) -> tuple[bool | None, str]:
    if not off.get("served") or not on.get("served") or None in (off.get("rss_mb"), on.get("rss_mb")):
        return None, f"not measured (off {off}, on {on})"
    same = off["served"] == on["served"]
    start = on["start_s"] <= off["start_s"] * (1 + START_SLACK) + START_EXTRA_S
    rss = on["rss_mb"] <= off["rss_mb"] * (1 + RSS_SLACK) + RSS_EXTRA_MB
    return same and start and rss, (f"served by {on['served']} (off {off['served']}), start {on['start_s']:.1f} s "
                                    f"(off {off['start_s']:.1f} s), RSS {on['rss_mb']:.0f} MB (off "
                                    f"{off['rss_mb']:.0f} MB)")


def verdict(parts: dict[str, tuple[bool | None, str]], evidence: str) -> dict:
    """parts: {part: (passed | None = not measured, what was seen)}."""
    words = "; ".join(f"{name}: {'passed' if ok else 'FAILED' if ok is False else 'not measured'} ({seen})"
                      for name, (ok, seen) in parts.items())
    failed = [name for name, (ok, _) in parts.items() if ok is False]
    if failed:
        return trial_rule.row(SWITCH, TRIAL, both=False, figure=f"{', '.join(failed)} failed: {words}",
                              evidence=evidence)
    if any(ok is None for ok, _ in parts.values()) or set(parts) != set(PARTS):
        return vd.row(SWITCH, TRIAL, "not_measured", words or "nothing ran", evidence)
    return trial_rule.row(SWITCH, TRIAL, both=True, figure=words, evidence=evidence)


class OtherModelServer:
    """Another program on colibrì's port, serving another model (the selector must not use or stop it)."""

    def __init__(self, port: int):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):                                   # noqa: N802 - http.server's name
                body = json.dumps({"data": [{"id": "another-model"}]} if "models" in self.path else {}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()


def turn(client, model: str, stop_on: str = "", timeout_s: float = 420.0, clock=time.monotonic) -> dict:
    """One turn: its text, statuses, error; stopped at once when a status contains `stop_on`."""
    conversation = str((client.create_conversation(model) or {}).get("id") or "")
    found = {"text": "", "statuses": [], "error": "", "stopped": False}
    started = clock()
    for event in client.stream_chat({"conversation_id": conversation, "message": ONE_LINE, "model": model,
                                     "effort": "fast", "freeze_memory": True}):
        kind = str(event.get("type") or "")
        if kind == "token":
            found["text"] += str(event.get("text") or "")
        elif kind == "status" and event.get("text"):
            found["statuses"].append(str(event["text"])[:300])
            if stop_on and stop_on in found["statuses"][-1].lower():
                client.stop(conversation)
                found["stopped"] = True
                break
        elif kind == "error":
            found["error"] = str(event.get("text") or event.get("message") or event)[:300]
        elif kind == "done":
            break
        if clock() - started > timeout_s:
            client.stop(conversation)
            found["error"] = f"no answer within {timeout_s:.0f} s"
            break
    found["seconds"] = round(clock() - started, 1)
    return found


def choose(client, model: str, engine: str) -> str:
    """PUT the user's engine for the model: '' when taken, else the engine's refusal (a 409 says why)."""
    try:
        client.request("PUT", f"/api/models/{model}/engine", {"engine": engine})
        return ""
    except Exception as exc:                                # noqa: BLE001 - the refusal is the finding
        return str(exc)[:300]


def owned_pids(client) -> dict[str, int]:
    try:
        rows = (client.get("/api/engines") or {}).get("engines") or []
    except Exception:                                       # noqa: BLE001 - nothing known then
        return {}
    return {str(row.get("name")): int(row["owned"]["pid"]) for row in rows if (row.get("owned") or {}).get("pid")}


def main(argv: list[str] | None = None) -> int:
    parser = common.parser(__doc__.split("\n\n")[0], engine=False)
    parser.add_argument("--chat-model", default="qwen3.5:4b")
    parser.add_argument("--base-model", default="", help="the Qwen3-1.7B Hugging Face folder (vLLM's model)")
    parser.add_argument("--date", default=date.today().isoformat())
    args = parser.parse_args(argv)
    common.finish_on_sigterm()
    out = args.facts.parent
    rows, status, numbers, text, parts, seen = [], "failed", {}, "", {}, {}
    copies = []
    try:
        from trial_staging import StagingCopy

        absent = available(args.base_model)
        gguf = json.loads((COLIBRI_IMPORT / "gguf.json").read_text(encoding="utf-8"))["gguf"] if not absent[
            "colibri"] else ""

        def start(arm: str, settings: list[str]):
            copy = StagingCopy(f"trials-{args.date}-selector-{arm}", [*settings, f"ollama.default_model={args.chat_model}"],
                               out / f"{TRIAL}.staging.log")
            copies.append(copy)
            began = time.monotonic()
            problem = copy.start()
            if problem:
                raise RuntimeError(f"the {arm} copy did not start: {problem}")
            return copy, common.client(copy.url), round(time.monotonic() - began, 1)

        def plain_turn(copy, client, seconds) -> dict:
            answer = turn(client, args.chat_model)
            pid = None
            try:
                pid = int((copy.data_dir / "run" / "engine.pid").read_text(encoding="utf-8").strip())
            except (OSError, ValueError, TypeError):
                pass
            return {"served": served(client.get("/api/system/metrics-live?requests=50"), args.chat_model),
                    "start_s": seconds, "rss_mb": rss_mb(pid), "error": answer["error"]}

        off_copy, off_client, off_s = start("off", [*BASE, "engines.selector=false"])
        seen["off"] = plain_turn(off_copy, off_client, off_s)
        off_copy.stop()
        on_copy, client, on_s = start("on", on_settings(gguf or "/nonexistent.gguf", args.base_model))
        seen["on"] = plain_turn(on_copy, client, on_s)
        parts["auto"] = auto_part(seen["off"], seen["on"])
        if absent["colibri"]:
            parts["fallback"] = parts["colibri"] = (None, absent["colibri"])
        else:
            choice = choose(client, LOCAL, "colibri") or "taken"
            with OtherModelServer(COLIBRI_PORT):
                seen["fallback"] = turn(client, LOCAL, stop_on="colibr")
            parts["fallback"] = (bool(seen["fallback"]["statuses"]) and not seen["fallback"]["error"],
                                 f"choice {choice}, statuses {seen['fallback']['statuses'][:2]}")
            target, weights = mapping(client, LOCAL).get("colibri", ("", ""))
            seen["colibri"] = turn(client, LOCAL)
            snapshot = client.get("/api/system/metrics-live?requests=50")
            engines = served(snapshot, LOCAL, (target,) if target else ())
            proven = attributed(snapshot, LOCAL, "colibri", target, weights)
            seen["colibri"].update(owned=owned_pids(client).get("colibri"), target=target, weights=weights)
            parts["colibri"] = (bool(seen["colibri"]["text"].strip()) and not seen["colibri"]["error"]
                                and "colibri" in engines and proven and bool(seen["colibri"]["owned"]),
                                f"answer {seen['colibri']['text'][:60]!r}, served by {engines} as {target or '?'} "
                                f"(weights {weights or 'not known'}, attributed: {proven}), "
                                f"{seen['colibri']['seconds']} s, error {seen['colibri']['error'] or 'none'}")
        if absent["vllm"]:
            parts["vllm"] = (None, absent["vllm"])
        else:
            model = f"{VLLM_ID}@vllm"
            seen["vllm_choice"] = choose(client, model, "vllm") or "taken"
            seen["vllm"] = turn(client, model)
            pids = owned_pids(client)
            seen["vllm"]["owned"] = pids.get("vllm")
            colibri_gone = not alive(seen.get("colibri", {}).get("owned"))
            engines = served(client.get("/api/system/metrics-live?requests=50"), model)
            parts["vllm"] = (bool(seen["vllm"]["text"].strip()) and not seen["vllm"]["error"] and "vllm" in engines
                             and bool(seen["vllm"]["owned"]) and colibri_gone,
                             f"answer {seen['vllm']['text'][:60]!r}, served by {engines}, {seen['vllm']['seconds']} s, "
                             f"colibrì stopped first: {colibri_gone}, error {seen['vllm']['error'] or 'none'}")
        started = [pid for pid in (seen.get("colibri", {}).get("owned"), seen.get("vllm", {}).get("owned")) if pid]
        on_copy.stop()
        for _ in range(45):
            if not any(alive(pid) for pid in started):
                break
            time.sleep(1)
        parts["shutdown"] = ((not any(alive(pid) for pid in started)) if started else None,
                             f"servers started {started}, alive after the shutdown "
                             f"{[pid for pid in started if alive(pid)]}")
        evidence = f"{TRIAL}.runs.json"
        (out / evidence).write_text(json.dumps({"parts": parts, "seen": seen}, indent=1, default=str),
                                    encoding="utf-8")
        rows = [verdict(parts, evidence)]
        numbers = {name: ok for name, (ok, _) in parts.items()}
        status = "passed"
        text = f"{SWITCH}: {rows[0]['verdict']} ({rows[0]['reason'][:200]})"
    except Exception as exc:                                # noqa: BLE001 - the trial records any failure
        text = f"{type(exc).__name__}: {exc}"
    finally:
        for copy in copies:
            copy.stop()
        rows = vd.complete(TRIAL, (SWITCH,), rows, f"the trial gave no verdict: {text}")
        for later in LATER:
            rows.append(vd.row(later, TRIAL, "not_measured", TOTAL_TIME_WHY.replace("RT-6's total-time selector", later)))
        vd.write_trial(out, TRIAL, rows)
        common.write_facts(args.facts, status, numbers, text)
    print(text, flush=True)
    return 0 if status == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
