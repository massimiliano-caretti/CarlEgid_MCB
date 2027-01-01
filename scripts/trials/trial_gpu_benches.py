"""
Trial gpu-benches (scripts/trials/run_all.py, the quiet block of the GPU lane): one short real run of each B-GPU /
B-ENGINE switch that an existing bench decides, in a row, each step within its own slot (STEPS: seconds). The
verdict of each step is the bench's own pre-registered rule (written in each bench's text before any run); a step
that cannot run (a missing model, binary or folder) is not_measured with why. Nothing is downloaded or pulled.

  nf4          scripts/bench/nf4_keep_bench.py (plain NF4 vs vproj_downproj, Qwen3-1.7B): steering.nf4_keep_bf16
  compile      scripts/training/lora_backend_bench.py, CarlEgid's backend, 15 steps, --bucket 64 without and with
               --compile: mlresearch.training_compile adopted when compile's tokens/s is higher by at least 2 % at an
               equal loss (the bench's loss_ok)
  parakeet     scripts/bench/stt_compare.py on the synthetic Italian set (made in --prepare) on the GPU:
               speech.stt_parakeet = accurate when Parakeet's WER <= large-v3's and its RTF lower, fast when WER <=
               small's and RTF lower, both when both hold
  speculation  scripts/bench/speculation_kind_ab.py, 1 repetition, on qwen3.5:4b's GGUF in llama-server:
               llamacpp.speculation_per_turn by the bench's own decision
  frame_labels scripts/bench/frame_labels_ab.py on 4 of its 10 scenes (qwen3-vl:8b): interface.camera_frame_labels
               by the plan's rule (f061-frame-labels: at least 1 unit better, none worse)
Reduced on purpose (indications, never claims): one round, few steps, few clips and scenes.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import trial_common as common  # noqa: E402
import trial_rule  # noqa: E402
import verdicts as vd  # noqa: E402

ROOT = common.ROOT
TRIAL = "gpu-benches"
GGUF = Path.home() / "00_MODELLI_LLM" / "qwen3.5-4b" / "qwen3.5-4b.llamacpp.gguf"
STEPS = {"nf4": 240, "compile": 300, "parakeet": 180, "speculation": 330, "frame_labels": 240}
COMPILE_GAIN = 0.02
SWITCHES = {"nf4": ("steering.nf4_keep_bf16",), "compile": ("mlresearch.training_compile",),
            "parakeet": ("speech.stt_parakeet",), "speculation": ("llamacpp.speculation_per_turn",),
            "frame_labels": ("interface.camera_frame_labels",)}


def read_json(path: Path) -> dict:
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def nf4_verdict(found: dict, evidence: str) -> dict:
    decided = (found.get("verdicts") or {}).get("INF-9")
    if decided not in ("KEEP", "DROP"):
        return vd.row("steering.nf4_keep_bf16", TRIAL, "not_measured", f"the bench gave no verdict ({decided})",
                      evidence, "vproj_downproj")
    ratio = found["verdicts"].get("ratio")
    return trial_rule.row("steering.nf4_keep_bf16", TRIAL, both=decided == "KEEP", evidence=evidence,
                          figure=f"INF-9 {decided}: vproj_downproj decodes at {ratio} x plain NF4 (needs >= 0.90)",
                          value="vproj_downproj")


def compile_verdict(rows: dict[str, dict], evidence: str) -> dict:
    base, compiled = rows.get("bucket") or {}, rows.get("compile") or {}
    if base.get("error") or compiled.get("error") or not base.get("tokens_per_s") or not compiled.get("tokens_per_s"):
        return trial_rule.row("mlresearch.training_compile", TRIAL, no_loss=False if compiled else None,
                              figure=f"a run failed: {base.get('error') or compiled.get('error') or 'no tokens/s'}",
                              evidence=evidence)
    ratio = round(compiled["tokens_per_s"] / base["tokens_per_s"], 3)
    return trial_rule.row("mlresearch.training_compile", TRIAL, no_loss=compiled.get("loss_ok") is not False,
                          gain=ratio >= 1 + COMPILE_GAIN, evidence=evidence,
                          figure=f"compile / bucket alone: {ratio} x tokens/s, loss_ok {compiled.get('loss_ok')} "
                                 f"(needs >= {1 + COMPILE_GAIN} and an equal loss)")


def parakeet_verdict(found: dict, evidence: str) -> dict:
    engines = {row.get("engine", ""): row for row in found.get("results") or [] if not row.get("skipped")}
    para = next((row for name, row in engines.items() if "parakeet" in name), None)
    large = next((row for name, row in engines.items() if "large" in name), None)
    small = next((row for name, row in engines.items() if "small" in name), None)
    if para is None:
        return vd.row("speech.stt_parakeet", TRIAL, "not_measured", "Parakeet did not run", evidence, "both")
    accurate = large is not None and para["wer"] <= large["wer"] and para["rtf"] < large["rtf"]
    fast = small is not None and para["wer"] <= small["wer"] and para["rtf"] < small["rtf"]
    value = "both" if accurate and fast else "accurate" if accurate else "fast" if fast else "off"
    figure = ", ".join(f"{name} WER {row['wer']:.3f} RTF {row['rtf']}" for name, row in engines.items())
    no_loss = (large is not None and para["wer"] <= large["wer"]) or (small is not None and para["wer"] <= small["wer"])
    return trial_rule.row("speech.stt_parakeet", TRIAL, no_loss=no_loss, gain=value != "off", evidence=evidence,
                          figure=f"{figure} (accurate needs WER <= large-v3 and a lower RTF, fast the same against "
                                 "small)", value=value if value != "off" else "both")


def speculation_verdict(report: str, evidence: str) -> dict:
    match = re.search(r"Decision: (switch llamacpp\.speculation_per_turn ON|keep it OFF)", report)
    if not match:
        return vd.row("llamacpp.speculation_per_turn", TRIAL, "not_measured", "the bench's report has no decision",
                      evidence)
    reasons = " ".join(line.strip("- ") for line in report.splitlines() if line.startswith("- "))[:300]
    return trial_rule.row("llamacpp.speculation_per_turn", TRIAL, both="ON" in match.group(1),
                          figure=reasons or match.group(1), evidence=evidence)


def frame_labels_verdict(found: dict, evidence: str) -> dict:
    summary = found.get("summary") or {}
    if summary.get("decision") not in ("ON", "OFF"):
        return vd.row("interface.camera_frame_labels", TRIAL, "not_measured", "the bench wrote no decision", evidence)
    return trial_rule.row("interface.camera_frame_labels", TRIAL, both=summary["decision"] == "ON", evidence=evidence,
                          figure=f"on better in {summary.get('on_better')} unit(s), worse in {summary.get('on_worse')} "
                                 "(4 scenes)")


class Steps:
    def __init__(self, args, run=subprocess.run):
        self.args, self.run, self.out = args, run, args.facts.parent
        self.rows: list[dict] = []
        self.log: list[str] = []

    def _call(self, name: str, command: list[str], timeout: int) -> subprocess.CompletedProcess | None:
        self.log.append(f"$ {' '.join(command)}")
        try:
            return self.run(command, cwd=str(ROOT), capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            self.log.append(f"{name}: stopped at its slot of {timeout} s")
            return None

    def skip(self, name: str, why: str) -> None:
        self.rows += [vd.row(switch, TRIAL, "not_measured", why, "") for switch in SWITCHES[name]]

    def nf4(self) -> None:
        if not self.args.base_model or not self.args.training_python:
            return self.skip("nf4", "no Qwen3-1.7B folder or training Python (--base-model, --training-python)")
        path = self.out / f"{TRIAL}.nf4.json"
        self._call("nf4", [self.args.training_python, str(ROOT / "scripts" / "bench" / "nf4_keep_bench.py"),
                           "--model", self.args.base_model, "--out", str(path)], STEPS["nf4"])
        self.rows.append(nf4_verdict(read_json(path), path.name))

    def compile(self) -> None:
        if not self.args.base_model or not self.args.training_python:
            return self.skip("compile", "no Qwen3-1.7B folder or training Python")
        found = {}
        for arm, extra in (("bucket", []), ("compile", ["--compile"])):
            path = self.out / f"{TRIAL}.compile-{arm}.json"
            self._call("compile", [self.args.training_python, str(ROOT / "scripts" / "training" /
                                                                  "lora_backend_bench.py"),
                                   "--model", self.args.base_model, "--backends", "carlegid", "--steps", "15",
                                   "--warmup", "3", "--bucket", "64", *extra, "--out", str(path),
                                   "--work", str(self.args.work / "compile")], STEPS["compile"] // 2)
            rows = read_json(path).get("rows") or []
            found[arm] = rows[0] if rows else {"error": "no row written"}
        self.rows.append(compile_verdict(found, f"{TRIAL}.compile-compile.json"))

    def parakeet(self) -> None:
        clips = self.args.samples / "stt" if self.args.samples else None
        if clips is None or not any(clips.glob("*.wav")):
            return self.skip("parakeet", "no synthetic speech set (run_all.py --prepare makes it)")
        path = self.out / f"{TRIAL}.stt.json"
        self._call("parakeet", [sys.executable, str(ROOT / "scripts" / "bench" / "stt_compare.py"), "--set",
                                str(clips), "--engines", "small,large-v3,parakeet", "--device", "cuda",
                                "--json", str(path)], STEPS["parakeet"])
        self.rows.append(parakeet_verdict(read_json(path), path.name))

    def speculation(self) -> None:
        if not GGUF.is_file():
            return self.skip("speculation", f"no GGUF at {GGUF}")
        tool = str(ROOT / "scripts" / "bench" / "speculation_kind_ab.py")
        known = set((ROOT / "data" / "bench" / "speculation_kind").glob("*.jsonl"))
        done = self._call("speculation", [sys.executable, tool, "run", "--gguf", str(GGUF), "--repetitions", "1",
                                          "--cap-minutes", "5"], STEPS["speculation"])
        new = sorted(set((ROOT / "data" / "bench" / "speculation_kind").glob("*.jsonl")) - known)
        if not new:
            why = f"no result written (exit {done.returncode if done else 'timeout'}): {(done.stdout if done else '')[-200:]}"
            return self.skip("speculation", why)
        report = self._call("speculation", [sys.executable, tool, "report", str(new[-1])], 60)
        self.rows.append(speculation_verdict(report.stdout if report else "", str(new[-1].relative_to(ROOT))))

    def frame_labels(self) -> None:
        if not self.args.vision_ok:
            return self.skip("frame_labels", "qwen3-vl:8b is not in Ollama (never pulled)")
        path = self.out / f"{TRIAL}.frame_labels.json"
        self._call("frame_labels", [sys.executable, str(ROOT / "scripts" / "bench" / "frame_labels_ab.py"),
                                    "--scenes", "4", "--out", str(path), "--live-check"], STEPS["frame_labels"])
        self.rows.append(frame_labels_verdict(read_json(path), path.name))


def main(argv: list[str] | None = None) -> int:
    parser = common.parser(__doc__.split("\n\n")[0], engine=False)
    parser.add_argument("--base-model", default="")
    parser.add_argument("--training-python", default="")
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--samples", type=Path, default=None)
    parser.add_argument("--vision-ok", action="store_true", help="qwen3-vl:8b is in Ollama (checked by the runner)")
    parser.add_argument("--only", action="append", choices=tuple(STEPS), default=[])
    args = parser.parse_args(argv)
    common.finish_on_sigterm()
    steps = Steps(args)
    status, text = "failed", ""
    try:
        for name in args.only or STEPS:
            getattr(steps, name)()
        counted = vd.counts(steps.rows)
        status = "passed" if steps.rows else "failed"
        text = f"{len(steps.rows)} switches: {counted['adopt']} adopt, {counted['keep_off']} keep off, " \
               f"{counted['not_measured']} not measured"
    except Exception as exc:                                # noqa: BLE001 - the trial records any failure
        text = f"{type(exc).__name__}: {exc}"
    finally:
        vd.write_trial(args.facts.parent, TRIAL, steps.rows)
        common.write_facts(args.facts, status, {"verdicts": vd.counts(steps.rows), "log": steps.log[-12:]}, text)
    print(text, flush=True)
    return 0 if status == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
