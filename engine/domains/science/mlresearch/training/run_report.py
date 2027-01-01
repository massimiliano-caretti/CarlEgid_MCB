"""
I213 M4: the two result files of a fine-tuning run that run_results.py links (finetune_read status, the MCP resources
of `carlegid mcp-serve`), written at the end of the run and of its evaluation gate.

  metrics/loss.png   the loss chart: the training loss of every logged step and the validation loss, from
                     metrics/history.jsonl (the worker's scalars, lora_scalars.HistorySink; an image run writes its
                     steps there too). Drawn by matplotlib (Agg) in this Python, else in the training Python (this
                     file run as a script: it needs nothing but the standard library and matplotlib), else written
                     by hand as metrics/loss.svg (no package at all). Written again at every end of the run (a
                     resumed run's chart grows).
  comparison.json    the base / tuned comparison of the evaluation gate (<run>/eval_gate.json, gate_job.py): the
  comparison.md      verdict and its reason, the arena leg (wins, losses, ties, win rate, interval, sign test), the
                     benchmark leg (pass rates and their delta), the training loss (first / last / best validation),
                     a few judged samples; JSON for programs, Markdown for people. Written when a gate finishes (a
                     stopped gate has no verdict: nothing is written).

Never raises into the run or the gate: a chart or a report that cannot be written is logged and left out. The
standard library only at import time (the training Python imports this file by path).
"""

from __future__ import annotations

import json
import logging
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

HISTORY = "history.jsonl"
LOSS_PNG, LOSS_SVG = "loss.png", "loss.svg"
COMPARISON_JSON, COMPARISON_MD = "comparison.json", "comparison.md"
MAX_POINTS = 2000
MAX_SAMPLES = 5
SAMPLE_CHARS = 400
CHART_TIMEOUT_S = 60
WIDTH, HEIGHT, MARGIN = 720, 400, 56
TRAIN_COLOR, EVAL_COLOR = "#2563eb", "#ea580c"


# --------------------------------------------------------------------------- #
# The loss chart
# --------------------------------------------------------------------------- #

def loss_points(run_dir: Path | str) -> tuple[list[tuple[int, float]], list[tuple[int, float]]]:
    """([(step, training loss)], [(step, validation loss)]) from metrics/history.jsonl, at most MAX_POINTS each."""
    train: list[tuple[int, float]] = []
    evals: list[tuple[int, float]] = []
    try:
        lines = (Path(run_dir) / "metrics" / HISTORY).read_text(encoding="utf-8").splitlines()
    except OSError:
        return [], []
    for line in lines:
        try:
            point = json.loads(line)
        except ValueError:
            continue
        if not isinstance(point, dict) or not isinstance(point.get("step"), int):
            continue
        for key, found in (("train/loss", train), ("eval/loss", evals)):
            value = point.get(key)
            if isinstance(value, (int, float)) and value == value and abs(value) != float("inf"):
                found.append((point["step"], float(value)))
    if len(train) > MAX_POINTS:                          # thinned evenly, the last step kept
        stride = -(-len(train) // MAX_POINTS)
        train = train[::stride] + ([train[-1]] if (len(train) - 1) % stride else [])
    return train, evals[-MAX_POINTS:]


def _png(train: list, evals: list, path: Path, title: str) -> bool:
    try:
        import matplotlib
        matplotlib.use("Agg")
        from matplotlib import pyplot
    except Exception:                                   # noqa: BLE001 - no matplotlib (or no backend): the SVG
        return False
    figure, axes = pyplot.subplots(figsize=(WIDTH / 100, HEIGHT / 100), dpi=100)
    try:
        if train:
            axes.plot([s for s, _ in train], [v for _, v in train], color=TRAIN_COLOR, linewidth=1.2,
                      label="training loss")
        if evals:
            axes.plot([s for s, _ in evals], [v for _, v in evals], color=EVAL_COLOR, linewidth=1.6, marker="o",
                      markersize=3, label="validation loss")
        axes.set_xlabel("step")
        axes.set_ylabel("loss")
        axes.set_title(title)
        axes.grid(True, alpha=0.3)
        axes.legend()
        figure.tight_layout()
        path.parent.mkdir(parents=True, exist_ok=True)
        figure.savefig(path, format="png")
    finally:
        pyplot.close(figure)
    return path.is_file()


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def svg_chart(train: list, evals: list, title: str) -> str:
    """The same chart by hand: two polylines on shared axes, the first / last step and the loss range labelled."""
    points = train + evals
    steps = [step for step, _ in points] or [0, 1]
    values = [value for _, value in points] or [0.0, 1.0]
    low_step, high_step = min(steps), max(steps)
    low, high = min(values), max(values)
    if high_step == low_step:
        high_step += 1
    if high - low < 1e-12:
        low, high = low - 0.5, high + 0.5
    inner_w, inner_h = WIDTH - 2 * MARGIN, HEIGHT - 2 * MARGIN

    def xy(step: int, value: float) -> str:
        x = MARGIN + (step - low_step) / (high_step - low_step) * inner_w
        y = MARGIN + (high - value) / (high - low) * inner_h
        return f"{x:.1f},{y:.1f}"

    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" '
             f'viewBox="0 0 {WIDTH} {HEIGHT}" font-family="sans-serif" font-size="12">',
             f'<rect width="{WIDTH}" height="{HEIGHT}" fill="white"/>',
             f'<text x="{WIDTH / 2:.0f}" y="24" text-anchor="middle" font-size="14">{_escape(title)}</text>',
             f'<line x1="{MARGIN}" y1="{HEIGHT - MARGIN}" x2="{WIDTH - MARGIN}" y2="{HEIGHT - MARGIN}" stroke="#555"/>',
             f'<line x1="{MARGIN}" y1="{MARGIN}" x2="{MARGIN}" y2="{HEIGHT - MARGIN}" stroke="#555"/>',
             f'<text x="{MARGIN}" y="{HEIGHT - MARGIN + 18}" text-anchor="middle">{low_step}</text>',
             f'<text x="{WIDTH - MARGIN}" y="{HEIGHT - MARGIN + 18}" text-anchor="middle">{high_step}</text>',
             f'<text x="{WIDTH / 2:.0f}" y="{HEIGHT - 12}" text-anchor="middle">step</text>',
             f'<text x="{MARGIN - 6}" y="{MARGIN + 4}" text-anchor="end">{high:.3g}</text>',
             f'<text x="{MARGIN - 6}" y="{HEIGHT - MARGIN + 4}" text-anchor="end">{low:.3g}</text>']
    for series, color, label, row in ((train, TRAIN_COLOR, "training loss", 0), (evals, EVAL_COLOR,
                                                                                 "validation loss", 1)):
        if not series:
            continue
        parts.append(f'<polyline fill="none" stroke="{color}" stroke-width="1.5" '
                     f'points="{" ".join(xy(step, value) for step, value in series)}"/>')
        y = MARGIN + 6 + 16 * row
        parts.append(f'<line x1="{WIDTH - MARGIN - 130}" y1="{y}" x2="{WIDTH - MARGIN - 110}" y2="{y}" '
                     f'stroke="{color}" stroke-width="2"/>')
        parts.append(f'<text x="{WIDTH - MARGIN - 104}" y="{y + 4}">{label}</text>')
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def write_loss_chart(run_dir: Path | str, python: str | None = None, runner: Any = subprocess.run,
                     in_process: bool = True) -> Path | None:
    """metrics/loss.png (matplotlib here, else in `python`), else metrics/loss.svg; None without loss points."""
    run_dir = Path(run_dir)
    train, evals = loss_points(run_dir)
    if not train and not evals:
        return None
    metrics = run_dir / "metrics"
    png, svg = metrics / LOSS_PNG, metrics / LOSS_SVG
    title = f"Loss of {run_dir.name}"
    try:
        if in_process and _png(train, evals, png, title):
            svg.unlink(missing_ok=True)
            return png
        if python and Path(python).is_file() and Path(python).resolve() != Path(sys.executable).resolve():
            png.unlink(missing_ok=True)                 # what is there after the call is this call's
            runner([python, str(Path(__file__).resolve()), "loss", str(run_dir)], capture_output=True,
                   timeout=CHART_TIMEOUT_S, check=False)
            if png.is_file():
                svg.unlink(missing_ok=True)
                return png
        metrics.mkdir(parents=True, exist_ok=True)
        svg.write_text(svg_chart(train, evals, title), encoding="utf-8")
        png.unlink(missing_ok=True)                     # never an older PNG beside a newer SVG
        return svg
    except Exception as exc:                            # noqa: BLE001 - a chart never fails a run
        logger.warning("loss chart of %s not written: %s", run_dir.name, exc)
        return None


# --------------------------------------------------------------------------- #
# The comparison report
# --------------------------------------------------------------------------- #

def _short(text: Any) -> str:
    text = str(text or "").strip()
    return text if len(text) <= SAMPLE_CHARS else text[:SAMPLE_CHARS - 3] + "..."


def comparison_of(run_dir: Path | str, record: dict) -> dict:
    """The comparison of a finished gate record (eval_gate.json), with the run's training loss beside it."""
    arena, bench = record.get("arena") or {}, record.get("benchmark") or {}
    train, evals = loss_points(run_dir)
    keys = ("won", "lost", "ties", "unjudged", "judged", "win_rate", "share_lo", "share_hi", "sign_p", "status",
            "reason")
    return {"version": 1, "run": record.get("run") or Path(run_dir).name, "written": time.time(),
            "verdict": record.get("verdict"), "code": record.get("code", ""), "why": record.get("why", ""),
            "models": record.get("models") or {}, "arena": {key: arena.get(key) for key in keys},
            "benchmark": {key: bench.get(key) for key in ("name", "chosen", "status", "base_rate", "tuned_rate",
                                                         "delta_points", "cases", "reason")},
            "training": {"steps": train[-1][0] if train else None, "first_loss": train[0][1] if train else None,
                         "last_loss": train[-1][1] if train else None,
                         "best_validation_loss": min(value for _, value in evals) if evals else None},
            "samples": [{"prompt": _short(sample.get("prompt")), "base": _short(sample.get("base")),
                         "tuned": _short(sample.get("tuned")), "winner": sample.get("winner")}
                        for sample in (record.get("samples") or [])[:MAX_SAMPLES]],
            "rule": record.get("rule") or {}, "gate_seconds": record.get("seconds")}


def _cell(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:.4g}"
    return str(value).replace("|", "\\|").replace("\n", " ")


def comparison_markdown(comparison: dict) -> str:
    models, arena, bench, train = (comparison["models"], comparison["arena"], comparison["benchmark"],
                                   comparison["training"])
    lines = [f"# Comparison of run {comparison['run']}", "",
             f"**Verdict: {comparison.get('verdict') or 'none'}** - {comparison.get('why') or ''}", "",
             f"Base `{models.get('base', '?')}`, tuned `{models.get('tuned', '?')}`, judge "
             f"`{models.get('judge', '?')}`.", "", "## Arena (held-out prompts, judged in both orders)", "",
             "| Won | Lost | Ties | Unjudged | Win rate | 95% interval of the share won | Sign test p | Leg |",
             "|---|---|---|---|---|---|---|---|",
             f"| {_cell(arena.get('won'))} | {_cell(arena.get('lost'))} | {_cell(arena.get('ties'))} | "
             f"{_cell(arena.get('unjudged'))} | {_cell(arena.get('win_rate'))} | {_cell(arena.get('share_lo'))} - "
             f"{_cell(arena.get('share_hi'))} | {_cell(arena.get('sign_p'))} | {_cell(arena.get('status'))} |", ""]
    if bench.get("chosen"):
        lines += [f"## Benchmark `{bench.get('name')}`", "", "| Base pass rate | Tuned pass rate | Delta (points) | "
                  "Cases | Leg |", "|---|---|---|---|---|",
                  f"| {_cell(bench.get('base_rate'))} | {_cell(bench.get('tuned_rate'))} | "
                  f"{_cell(bench.get('delta_points'))} | {_cell(bench.get('cases'))} | {_cell(bench.get('status'))} |",
                  ""]
    else:
        lines += ["No benchmark was chosen.", ""]
    lines += ["## Training", "", f"Steps {_cell(train.get('steps'))}, training loss {_cell(train.get('first_loss'))} "
              f"-> {_cell(train.get('last_loss'))}, best validation loss {_cell(train.get('best_validation_loss'))}.",
              ""]
    if comparison["samples"]:
        lines += ["## Samples", ""]
        for index, sample in enumerate(comparison["samples"], 1):
            lines += [f"### {index}. winner: {sample.get('winner') or 'none'}", "",
                      f"**Prompt:** {_cell(sample['prompt'])}", "", f"**Base:** {_cell(sample['base'])}", "",
                      f"**Tuned:** {_cell(sample['tuned'])}", ""]
    return "\n".join(lines).rstrip() + "\n"


def write_comparison(run_dir: Path | str, record: dict | None = None) -> dict | None:
    """comparison.json and comparison.md from a finished gate record (read from eval_gate.json when not given)."""
    run_dir = Path(run_dir)
    try:
        if record is None:
            record = json.loads((run_dir / "eval_gate.json").read_text(encoding="utf-8"))
        if not isinstance(record, dict) or record.get("status") != "finished" or not record.get("verdict"):
            return None
        comparison = comparison_of(run_dir, record)
        (run_dir / COMPARISON_JSON).write_text(json.dumps(comparison, indent=1, ensure_ascii=False) + "\n",
                                               encoding="utf-8")
        (run_dir / COMPARISON_MD).write_text(comparison_markdown(comparison), encoding="utf-8")
        return comparison
    except Exception as exc:                            # noqa: BLE001 - a report never fails the gate
        logger.warning("comparison of %s not written: %s", run_dir.name, exc)
        return None


def finish_run(run_dir: Path | str, job: dict | None = None) -> None:
    """At the end of a run (the supervisor): the loss chart, drawn in the training Python when this one cannot."""
    write_loss_chart(run_dir, python=(job or {}).get("python"))


if __name__ == "__main__":                               # the training Python: python run_report.py loss RUN_DIR
    if len(sys.argv) == 3 and sys.argv[1] == "loss":
        points = loss_points(sys.argv[2])
        sys.exit(0 if _png(*points, Path(sys.argv[2]) / "metrics" / LOSS_PNG,
                           f"Loss of {Path(sys.argv[2]).name}") else 1)
    sys.exit(2)
