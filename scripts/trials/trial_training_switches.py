"""
Trial training-switches (scripts/trials/run_all.py): the training switches of group B-GPU that the PC-5.1 bench does
not cover, each by one short real run of the Studio's own route (POST /api/training/start, as trial_guided.py) on
Qwen3-1.7B QLoRA, both arms on their own staging copies (the switch is a setting the run reads at its start):

  packing   mlresearch.training_packing: the same small SFT run (RUN_ROWS arithmetic rows, 1 epoch) on the baseline
            copy and on a copy with packing on. Adopt when the run's trained seconds are at least 10 % shorter and
            its final loss is within LOSS_SLACK of the baseline's (the control: an equal loss)
  grpo      mlresearch.training_grpo_rollout = llama_server: a GRPO run on GRPO_PROMPTS arithmetic prompts with a
            checked answer, on the baseline copy (rollout off: transformers' generate) and on a copy with the
            llama-server rollout. Adopt when its seconds are at least 1.3 x shorter and its final validation loss
            (1 - the mean reward) within REWARD_SLACK of off's (the on_when's reward curve, reduced to its end)
  image / video   mlresearch.training_image_transformer and training_video: the training code (image_flow.py) loads
            FLUX.1 / SD3 / Wan 2.1 diffusers folders; this computer has Z-Image-Turbo, FLUX-3-Image-Klein (GGUF) and
            Wan2.2-TI2V-5B (GGUF) as ComfyUI single files (fp8 text encoders), and no diffusers in the training
            Python: both are not_measured with that reason (nothing is downloaded or converted). Adapting image_flow.py
            to single-file Z-Image / Wan 2.2 needs those files loaded to be checked: left open (see the trials README).
Reduced on purpose: a handful of steps per arm, one run each. The verdicts are indications, never claims.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import trial_common as common  # noqa: E402
import verdicts as vd  # noqa: E402

TRIAL = "training-switches"
RUN_ROWS = 64
GRPO_PROMPTS = 12
LOSS_SLACK = 0.05
REWARD_SLACK = 0.10
PACKING_GAIN, GRPO_SPEEDUP = 0.10, 1.3
LOCAL_MEDIA = "Z-Image-Turbo, FLUX-3-Image-Klein and Wan2.2-TI2V-5B are ComfyUI single files (fp8 text encoders, GGUF " \
              "transformers); image_flow.py loads FLUX.1 / SD3 / Wan 2.1 diffusers folders and the training Python has " \
              "no diffusers"


def grpo_rows(count: int = GRPO_PROMPTS, seed: int = 11) -> list[dict]:
    import random
    rng = random.Random(seed)
    rows = []
    for _ in range(count):
        a, b = rng.randint(2, 40), rng.randint(2, 40)
        rows.append({"prompt": f"Compute {a} + {b}. End with 'Answer: <number>'.",
                     "reward": {"kind": "answer", "expected": str(a + b)}})
    return rows


def packing_verdict(off: dict, on: dict, evidence: str) -> dict:
    if not off.get("finished") or not on.get("finished"):
        return vd.row("mlresearch.training_packing", TRIAL, "not_measured" if not off.get("finished") else "keep_off",
                      f"a run did not finish (off {off.get('status')}, on {on.get('status')})", evidence)
    faster = on["seconds"] <= (1 - PACKING_GAIN) * off["seconds"]
    equal = on.get("loss") is not None and off.get("loss") is not None and abs(on["loss"] - off["loss"]) <= LOSS_SLACK
    return vd.row("mlresearch.training_packing", TRIAL, "adopt" if faster and equal else "keep_off",
                  f"trained {off['seconds']} s off, {on['seconds']} s on; loss {off.get('loss')} -> {on.get('loss')} "
                  f"(needs 10 % faster and a loss within {LOSS_SLACK})", evidence)


def grpo_verdict(off: dict, on: dict, evidence: str) -> dict:
    if not off.get("finished") or not on.get("finished"):
        return vd.row("mlresearch.training_grpo_rollout", TRIAL,
                      "not_measured" if not off.get("finished") else "keep_off",
                      f"a run did not finish (off {off.get('status')}, llama_server {on.get('status')})", evidence,
                      "llama_server")
    faster = on["seconds"] * GRPO_SPEEDUP <= off["seconds"]
    equal = on.get("loss") is not None and off.get("loss") is not None and on["loss"] - off["loss"] <= REWARD_SLACK
    return vd.row("mlresearch.training_grpo_rollout", TRIAL, "adopt" if faster and equal else "keep_off",
                  f"GRPO {off['seconds']} s off, {on['seconds']} s with llama_server; validation loss {off.get('loss')}"
                  f" -> {on.get('loss')} (needs 1.3 x shorter and at most {REWARD_SLACK} worse)", evidence,
                  "llama_server")


class Runs:
    def __init__(self, base_model: str, work: Path, out: Path, make_copy, make_client, sleep=time.sleep):
        self.base, self.work, self.out = base_model, work, out
        self.make_copy, self.make_client, self.sleep = make_copy, make_client, sleep
        self.results: dict = {}

    def run_on(self, name: str, settings: list[str], kinds: tuple[str, ...]) -> None:
        import trial_guided
        copy = self.make_copy(name, settings)
        why = copy.start()
        if why:
            for kind in kinds:
                self.results[(name, kind)] = {"status": f"copy did not start: {why}"}
            return
        try:
            guided = trial_guided.Guided(self.make_client(copy), self.base, sleep=self.sleep)
            for kind in kinds:
                self.results[(name, kind)] = self._one(guided, name, kind)
        finally:
            copy.stop()

    def _one(self, guided, name: str, kind: str) -> dict:
        import trial_guided
        for key in ("loss", "step", "total_steps"):
            guided.numbers.pop(key, None)                 # the numbers of this run only
        try:
            if kind == "sft":
                data = guided.data(trial_guided.write_dataset(self.work / f"{name}-sft", RUN_ROWS))
                args = {"base_model": self.base, "data": data, "epochs": 1, "max_seq": 256, "name": f"trial-{name}"}
            else:
                folder = self.work / f"{name}-grpo"
                folder.mkdir(parents=True, exist_ok=True)
                (folder / "train.jsonl").write_text("".join(json.dumps(r) + "\n" for r in grpo_rows()), "utf-8")
                args = {"base_model": self.base, "data": str(folder), "epochs": 1, "max_seq": 256,
                        "name": f"trial-{name}-grpo", "objective": "grpo"}
            started = guided.engine.post("/api/training/start", {"args": args, "confirm": True})
            handle = common.find_key(started, "handle")
            if not handle:
                return {"status": f"no handle: {json.dumps(started)[:200]}"}
            begun, paused = time.monotonic(), guided.paused_s
            status = guided.follow_run(handle)
            seconds = round(time.monotonic() - begun - (guided.paused_s - paused), 1)
            return {"status": status, "finished": status == "finished", "seconds": seconds,
                    "loss": guided.numbers.get("loss"), "steps": guided.numbers.get("step")}
        except Exception as exc:                            # noqa: BLE001 - one run's failure is its result
            return {"status": f"{type(exc).__name__}: {getattr(exc, 'detail', exc)}"[:200]}


def main(argv: list[str] | None = None) -> int:
    parser = common.parser(__doc__.split("\n\n")[0], engine=False)
    parser.add_argument("--base-model", required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--date", default=time.strftime("%Y-%m-%d"))
    args = parser.parse_args(argv)
    common.finish_on_sigterm()
    from trial_staging import StagingCopy
    out = args.facts.parent

    def make_copy(name: str, settings: list[str]):
        return StagingCopy(f"trials-{args.date}-training-{name}", settings, out / f"{TRIAL}.staging.log")

    def make_client(copy):
        import os
        os.environ.update(copy.env)
        return common.client(copy.url)

    runs = Runs(args.base_model, args.work, out, make_copy, make_client)
    rows: list[dict] = []
    status, text = "failed", ""
    try:
        args.work.mkdir(parents=True, exist_ok=True)
        runs.run_on("base", [], ("sft", "grpo"))
        runs.run_on("packing", ["mlresearch.training_packing=true"], ("sft",))
        runs.run_on("rollout", ["mlresearch.training_grpo_rollout=llama_server"], ("grpo",))
        evidence = f"{TRIAL}.runs.json"
        (out / evidence).write_text(json.dumps({f"{k[0]}/{k[1]}": v for k, v in runs.results.items()}, indent=1),
                                    encoding="utf-8")
        get = runs.results.get
        rows = [packing_verdict(get(("base", "sft"), {}), get(("packing", "sft"), {}), evidence),
                grpo_verdict(get(("base", "grpo"), {}), get(("rollout", "grpo"), {}), evidence)]
        rows += [vd.row(switch, TRIAL, "not_measured", LOCAL_MEDIA, "") for switch in
                 ("mlresearch.training_image_transformer", "mlresearch.training_video")]
        status = "passed" if any(item.get("finished") for item in runs.results.values()) else "failed"
        text = "; ".join(f"{row['switch']}: {row['verdict']}" for row in rows)
    except Exception as exc:                                # noqa: BLE001 - the trial records any failure
        text = f"{type(exc).__name__}: {exc}"
    finally:
        vd.write_trial(out, TRIAL, rows)
        common.write_facts(args.facts, status, {"verdicts": vd.counts(rows)}, text)
    print(text, flush=True)
    return 0 if status == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
