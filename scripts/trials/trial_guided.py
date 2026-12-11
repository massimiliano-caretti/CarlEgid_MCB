"""
Trial PC-5.4 + PC-5.3 (scripts/trials/run_all.py): the Studio's guided path, step by step through the same routes the
page calls (docs/manual/training.md "Guided path"), on the trials' staging engine, then the evaluation gate on that
run's output. A thin wrapper: every step is the engine's own code.

  1 data      a small generated chat dataset (DATASET_ROWS short arithmetic conversations, written here, in the
              scratch folder) -> POST /api/training/guided/dataset/check, .../prepare, .../sample-read
  2-3 run     POST /api/training/start (QLoRA as the plan chooses, 1 epoch: about 100 steps), followed until it ends
  4 gate      the run's adapter and its base folder served through PyTorch (PUT /api/steering/models, the gate
              dialog's "Serve the run through PyTorch"), then POST /api/training/runs/{handle}/gate with --gate-prompts
              prompts, followed until its verdict
While the GPU is busy (a chat on the live CarlEgid), the run is stopped (a checkpoint first) and resumed after; a gate
in progress is stopped and started again. Nothing is exported or published.
"""

from __future__ import annotations

import json
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import trial_common as common  # noqa: E402

DATASET_ROWS = 222                      # ~200 for training after the 10 % validation split
POLL_S = 15.0
ENDED = ("finished", "failed", "stopped", "refused")


def dataset_rows(count: int = DATASET_ROWS, seed: int = 7) -> list[dict]:
    """Short conversations with one fixed answer format the tuned model can learn in 100 steps."""
    rng = random.Random(seed)
    rows = []
    for _ in range(count):
        a, b = rng.randint(2, 99), rng.randint(2, 99)
        op, value = rng.choice((("+", a + b), ("-", a - b), ("*", a * b)))
        rows.append({"messages": [{"role": "user", "content": f"Compute {a} {op} {b}."},
                                  {"role": "assistant", "content": f"Result: {value}. ({a} {op} {b} = {value})"}]})
    return rows


def write_dataset(folder: Path, count: int = DATASET_ROWS) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "arithmetic_chat.jsonl"
    path.write_text("".join(json.dumps(row) + "\n" for row in dataset_rows(count)), encoding="utf-8")
    return path


class Guided:
    def __init__(self, engine, base_model: str, busy=None, sleep=time.sleep, log=print):
        from supervise import gpu_busy_reason
        self.engine, self.base, self.sleep, self.log = engine, base_model, sleep, log
        self.busy = busy or gpu_busy_reason
        self.numbers: dict = {}
        self.paused_s = 0.0

    def data(self, source: Path) -> str:
        checked = self.engine.post("/api/training/guided/dataset/check", {"path": str(source),
                                                                          "tokenizer": self.base})
        self.numbers["check_problems"] = [p.get("code") for p in checked.get("problems") or []]
        prepared = self.engine.post("/api/training/guided/dataset/prepare", {"source": str(source),
                                                                             "name": "trial_arithmetic",
                                                                             "tokenizer": self.base})
        folder = prepared["folder"]
        self.numbers["rows"] = common.find_key(prepared.get("summary"), "train") or prepared.get("summary")
        self.engine.post("/api/training/guided/dataset/sample-read", {"path": folder})
        return folder

    def train(self, data: str) -> str:
        body = {"args": {"base_model": self.base, "data": data, "epochs": 1, "max_seq": 512,
                         "name": "trial-guided"}, "confirm": True}
        started = self.engine.post("/api/training/start", body)
        handle = common.find_key(started, "handle")
        if not handle:
            raise RuntimeError(f"no run handle in the start's answer: {json.dumps(started)[:300]}")
        begun = time.monotonic()
        status = self.follow_run(handle)
        self.numbers.update(run_status=status, train_min=round((time.monotonic() - begun - self.paused_s) / 60, 1))
        return handle

    def follow_run(self, handle: str) -> str:
        path = f"/api/training/runs/{handle}"
        while True:
            self.paused_s += common.wait_while_busy(
                self.busy, lambda: self.engine.post(f"{path}/stop"),
                lambda: self.engine.post(f"{path}/resume", {"confirm": True}), self.sleep)
            view = self.engine.get(path)
            status = str(common.find_key(view, "status") or "")
            for key in ("step", "total_steps", "loss"):
                value = common.find_key(view, key)
                if value is not None:
                    self.numbers[key] = value
            if status in ENDED:
                return status
            self.sleep(POLL_S)

    def gate(self, handle: str, prompts: int) -> dict:
        path = f"/api/training/runs/{handle}/gate"
        view = self.engine.get(path)
        if not view.get("defaults", {}).get("tuned") and view.get("has_adapter"):
            self.engine.request("PUT", "/api/steering/models", {"name": handle, "path": view["adapter_path"]})
            if view.get("base_folder"):
                self.engine.request("PUT", "/api/steering/models", {"name": f"{handle}-base",
                                                                     "path": view["base_folder"]})
            view = self.engine.get(path)
        chosen = view.get("defaults") or {}
        sources = view.get("sources") or {}
        source = next((name for name in ("holdout", "validation") if sources.get(name)), "validation")
        body = {"base_model": chosen.get("base", ""), "tuned_model": chosen.get("tuned", ""),
                "judge_model": chosen.get("judge", ""), "source": source, "benchmark": "smoke", "prompts": prompts,
                "confirm": True}
        self.numbers["gate_models"] = {key: body[key] for key in ("base_model", "tuned_model", "judge_model")}
        begun = time.monotonic()
        self.engine.post(path, body)
        while True:
            restart = []
            self.paused_s += common.wait_while_busy(
                self.busy, lambda: (self.engine.post("/api/training/gate/stop"), restart.append(1)),
                lambda: self.engine.post(path, body), self.sleep)
            view = self.engine.get(path)
            job = view.get("job") or {}
            record = view.get("record") or {}
            if record.get("verdict") and not job.get("running"):
                arena, bench = record.get("arena") or {}, record.get("benchmark") or {}
                self.numbers.update(verdict=record["verdict"], win_rate=arena.get("win_rate"),
                                    sign_p=arena.get("sign_p"), won=arena.get("won"), lost=arena.get("lost"),
                                    delta_points=bench.get("delta_points"),
                                    gate_min=round((time.monotonic() - begun) / 60, 1))
                return record
            if job and not job.get("running") and not restart and job.get("error"):
                raise RuntimeError(f"the gate ended without a verdict: {job.get('error')}")
            self.sleep(POLL_S)


def main(argv: list[str] | None = None) -> int:
    parser = common.parser(__doc__.split("\n\n")[0])
    parser.add_argument("--base-model", required=True)
    parser.add_argument("--gate-prompts", type=int, default=16)
    parser.add_argument("--rows", type=int, default=DATASET_ROWS, help="dataset rows (about 2 rows a step)")
    args = parser.parse_args(argv)
    common.check_engine(args.engine)
    common.finish_on_sigterm()
    guided = Guided(common.client(args.engine), args.base_model)
    status, text = "failed", ""
    try:
        data = guided.data(write_dataset(args.work, args.rows))
        handle = guided.train(data)
        if guided.numbers.get("run_status") != "finished":
            text = f"the run ended {guided.numbers.get('run_status')}: no gate"
        else:
            record = guided.gate(handle, args.gate_prompts)
            status = "passed"
            text = (f"run finished ({guided.numbers.get('step')} steps, loss {guided.numbers.get('loss')}); "
                    f"gate verdict: {record.get('verdict')}")
    except Exception as exc:                                # noqa: BLE001 - the trial records any failure
        text = f"{type(exc).__name__}: {getattr(exc, 'detail', exc)}"
    finally:
        guided.numbers["paused_min"] = round(guided.paused_s / 60, 1)
        common.write_facts(args.facts, status, guided.numbers, text)
    print(text, flush=True)
    return 0 if status == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
