"""
Metric comparison of a run against its baseline, shared by the RAG bench, the capability eval and the release gate
(To-do list 3, M1). Every threshold is RELATIVE, with an absolute floor below which a difference is noise, so the
same rules hold on any machine:

  quality     higher is better (pass rate, recall, MRR...): a regression when it drops by more than `tolerance`
              (absolute, default 0: deterministic suites must not lose anything)
  time        lower is better (seconds): a regression when it grows by more than `regression_pct` percent AND by
              more than `time_floor_s` seconds
  resource    lower is better (peak RAM / VRAM in MB): a regression when it grows by more than `resource_pct`
              percent AND by more than `resource_floor_mb`
  latency     lower is better (time to first token, s): `latency_pct` percent AND `latency_floor_s` seconds
  count       lower is better (prompt / prefill tokens): `count_pct` percent AND `count_floor` tokens
  rate        higher is better (prefill / generation tokens/s): a regression when it DROPS by more than `rate_pct`
              percent AND by more than `rate_floor` tokens/s

A metric missing on either side is "unknown" (reported, never a regression). Two runs measured on different setups
(another model digest, num_ctx, Ollama version, GPU driver...: bench_fingerprint.py) are compared with
comparable=False: every row is "not comparable", never a regression. gate_code(): 1 when a row regressed.
"""

from __future__ import annotations

from dataclasses import dataclass

QUALITY, TIME, RESOURCE = "quality", "time", "resource"
LATENCY, COUNT, RATE = "latency", "count", "rate"
NOT_COMPARABLE = "not comparable"
TOLERANCE = 0.0
REGRESSION_PCT = 25.0
TIME_FLOOR_S = 5.0
RESOURCE_PCT = 20.0
RESOURCE_FLOOR_MB = 512.0
LATENCY_PCT = 25.0
LATENCY_FLOOR_S = 0.25
COUNT_PCT = 20.0
COUNT_FLOOR = 500.0
RATE_PCT = 15.0
RATE_FLOOR = 2.0


@dataclass
class Limits:
    tolerance: float = TOLERANCE
    regression_pct: float = REGRESSION_PCT
    time_floor_s: float = TIME_FLOOR_S
    resource_pct: float = RESOURCE_PCT
    resource_floor_mb: float = RESOURCE_FLOOR_MB
    latency_pct: float = LATENCY_PCT
    latency_floor_s: float = LATENCY_FLOOR_S
    count_pct: float = COUNT_PCT
    count_floor: float = COUNT_FLOOR
    rate_pct: float = RATE_PCT
    rate_floor: float = RATE_FLOOR

    def growth_limit(self, kind: str) -> tuple[float, float]:
        """(percent, absolute floor) of a lower-is-better kind (time, resource, latency, count)."""
        return {TIME: (self.regression_pct, self.time_floor_s), RESOURCE: (self.resource_pct, self.resource_floor_mb),
                LATENCY: (self.latency_pct, self.latency_floor_s),
                COUNT: (self.count_pct, self.count_floor)}[kind]


def compare_metric(name: str, kind: str, base, cur, limits: Limits | None = None, comparable: bool = True) -> dict:
    """
    One metric: {metric, kind, base, cur, delta, verdict} with verdict ok / better / regression / unknown, or
    "not comparable" for two runs of different setups (comparable=False: the delta is shown, never judged).
    """
    limits = limits or Limits()
    row = {"metric": name, "kind": kind, "base": base, "cur": cur, "delta": None, "verdict": "unknown"}
    if not isinstance(base, (int, float)) or not isinstance(cur, (int, float)) or isinstance(base, bool) or isinstance(cur, bool):
        return row
    delta = cur - base
    row["delta"] = round(delta, 4)
    if not comparable:
        row["verdict"] = NOT_COMPARABLE
        return row
    if kind == QUALITY:
        row["verdict"] = "regression" if delta < -limits.tolerance - 1e-9 else ("better" if delta > 0 else "ok")
        return row
    if kind == RATE:                                   # higher is better: the drop is judged like a growth
        delta = -delta
    pct, floor = (limits.rate_pct, limits.rate_floor) if kind == RATE else limits.growth_limit(kind)
    grew_pct = (delta * 100.0 / base) if base else (100.0 if delta > 0 else 0.0)
    if delta > floor and grew_pct > pct:
        row["verdict"] = "regression"
    elif delta < -floor and grew_pct < -pct:
        row["verdict"] = "better"
    else:
        row["verdict"] = "ok"
    return row


def compare_metrics(base: dict, cur: dict, kinds: dict[str, str], limits: Limits | None = None,
                    prefix: str = "", comparable: bool = True) -> list[dict]:
    """Every metric of `kinds` ({name: kind}) present in base or cur."""
    return [compare_metric(prefix + name, kind, base.get(name), cur.get(name), limits, comparable)
            for name, kind in kinds.items() if name in base or name in cur]


def gate_code(rows: list[dict]) -> int:
    return 1 if any(row["verdict"] == "regression" for row in rows) else 0


def format_rows(rows: list[dict], title: str) -> str:
    def cell(value) -> str:
        if value is None:
            return "-"
        return f"{value:.3f}".rstrip("0").rstrip(".") if isinstance(value, float) else str(value)

    lines = [title, f"{'metric':<40} {'base':>10} {'current':>10} {'delta':>10}  verdict", "-" * 82]
    for row in rows:
        lines.append(f"{row['metric'][:40]:<40} {cell(row['base']):>10} {cell(row['cur']):>10} {cell(row['delta']):>10}  "
                     f"{row['verdict'].upper()}")
    regressions = sum(row["verdict"] == "regression" for row in rows)
    apart = sum(row["verdict"] == NOT_COMPARABLE for row in rows)
    lines.append(f"{regressions} regression(s)" if regressions else
                 f"NOT COMPARABLE: {apart} metric(s) measured on different setups, none judged" if apart else
                 "no regression")
    return "\n".join(lines)
