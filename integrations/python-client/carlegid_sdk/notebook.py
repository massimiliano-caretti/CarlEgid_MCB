"""
Notebooks (docs/SDK_PLAN.md phase 4): results shown as HTML in Jupyter, repeatable settings and comparison tables.

    result                                  a ResultMessage displays itself (answer, model, time, tokens, steps)
    repeatable(options, seed=42)            the same settings for every run: frozen memory (nothing learned is used
                                            or learned), no question to anybody, no self note, fixed effort and,
                                            with a seed, every model call of the turn sampled with it
    compare({("qwen3", "plain"): r1, ...})  a ComparisonTable (model x strategy): .rows, text, HTML in Jupyter
    await trace(transport, chat)            the chat's latest turn trace as a TraceView: one row per model call,
                                            tool and event (time, model or name, seconds, tokens, seed); text, HTML
                                            in Jupyter. The engine writes traces in agent.trace_mode (owner only)
"""

from __future__ import annotations

import asyncio
import html
import urllib.parse
from dataclasses import dataclass, field
from typing import Any

from carlegid_sdk.options import CarlEgidOptions

REPEATABLE = {"freeze_memory": True, "autonomous": True, "self_note": False}


def repeatable(options: CarlEgidOptions | None = None, seed: int | None = None) -> CarlEgidOptions:
    base = options or CarlEgidOptions()
    effort = base.effort if base.effort != "auto" else "normal"   # "auto" would choose per request
    if seed is not None and not 0 <= int(seed) < 2 ** 31:
        raise ValueError("seed must be between 0 and 2**31 - 1")
    fixed = {**REPEATABLE, **({"seed": int(seed)} if seed is not None else {})}
    return base.copy(effort=effort, extra={**base.extra, **fixed})


def result_html(result: Any) -> str:
    usage = result.usage
    facts = [f"model {result.model or '-'}", f"{result.duration_s:g} s", f"{usage.output_tokens} tokens",
             f"{usage.steps} steps"] + (["error: " + result.error] if result.error else [])
    body = html.escape(result.result).replace("\n", "<br>")
    return (f"<div><div style='white-space:normal'>{body}</div>"
            f"<small>{html.escape(' · '.join(facts))}</small></div>")


@dataclass
class ComparisonTable:
    rows: list[dict] = field(default_factory=list)
    columns: tuple[str, ...] = ("model", "strategy", "ok", "seconds", "tokens", "steps")

    def __str__(self) -> str:
        lines = ["\t".join(self.columns)]
        lines += ["\t".join(str(row[name]) for name in self.columns) for row in self.rows]
        return "\n".join(lines)

    def _repr_html_(self) -> str:
        head = "".join(f"<th>{html.escape(name)}</th>" for name in self.columns)
        body = "".join("<tr>" + "".join(f"<td>{html.escape(str(row[name]))}</td>" for name in self.columns) + "</tr>"
                       for row in self.rows)
        return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def compare(results: dict[tuple[str, str], Any]) -> ComparisonTable:
    """One row per (model, strategy) result, in the order given."""
    return ComparisonTable([{"model": model, "strategy": strategy, "ok": not result.is_error,
                             "seconds": result.duration_s, "tokens": result.usage.output_tokens,
                             "steps": result.usage.steps}
                            for (model, strategy), result in results.items()])


# -- traces (S4) -------------------------------------------------------------------------------------------------------

TRACE_COLUMNS = ("t", "type", "what", "seconds", "tokens", "seed", "note")


def _trace_row(record: dict, start: float) -> dict:
    kind = record.get("type", "")
    moment = record.get("time")
    row = {"t": round(moment - start, 2) if isinstance(moment, (int, float)) else "", "type": kind, "what": "",
           "seconds": "", "tokens": "", "seed": "", "note": ""}
    if kind == "call":
        options = record.get("options") or {}
        row.update(what=f"{record.get('model', '')} ({record.get('kind', '')})", seconds=record.get("wall_s", ""),
                   tokens=record.get("eval_count", ""), seed=options.get("seed", ""),
                   note=", ".join(c.get("name", "") if isinstance(c, dict) else str(c)
                                  for c in record.get("tool_calls") or []) or record.get("error", "") or "")
    elif kind == "tool":
        row.update(what=record.get("name", ""), seconds=record.get("duration_s", ""),
                   note="denied" if record.get("denied") else ("ok" if record.get("ok") else "failed"))
    elif kind == "event":
        row.update(what=record.get("kind", ""), note=str(record.get("text", ""))[:160])
    else:
        row.update(what=str(record.get("reason", "")))
    return {name: ("" if value is None else value) for name, value in row.items()}


@dataclass
class TraceView:
    """A turn trace without its prompts: .records as the engine sent them, .rows for display."""
    name: str
    records: list[dict] = field(default_factory=list)

    @property
    def rows(self) -> list[dict]:
        times = [r["time"] for r in self.records if isinstance(r.get("time"), (int, float))]
        start = min(times) if times else 0.0
        return [_trace_row(record, start) for record in self.records]

    @property
    def seeds(self) -> list[int]:
        """The seeds the model calls sampled with (a repeatable turn: one value)."""
        found = [(r.get("options") or {}).get("seed") for r in self.records if r.get("type") == "call"]
        return [seed for seed in found if seed is not None]

    def __str__(self) -> str:
        lines = ["\t".join(TRACE_COLUMNS)]
        lines += ["\t".join(str(row[name]) for name in TRACE_COLUMNS) for row in self.rows]
        return "\n".join(lines)

    def _repr_html_(self) -> str:
        head = "".join(f"<th>{html.escape(name)}</th>" for name in TRACE_COLUMNS)
        body = "".join("<tr>" + "".join(f"<td>{html.escape(str(row[name]))}</td>" for name in TRACE_COLUMNS) + "</tr>"
                       for row in self.rows)
        return (f"<div><b>{html.escape(self.name)}</b><table><thead><tr>{head}</tr></thead>"
                f"<tbody>{body}</tbody></table></div>")


async def trace(transport: Any, conversation_id: str, name: str = "latest") -> TraceView:
    """The chat's trace `name` ("latest" = the newest) through GET /api/traces/{chat}/{name}/timeline (owner only)."""
    chat, file = urllib.parse.quote(conversation_id, safe=""), urllib.parse.quote(name, safe="")
    path = f"/api/traces/{chat}/{file}/timeline"         # one literal: the engine's route contract sees it
    data = await asyncio.to_thread(transport.request, "GET", path, None) or {}
    return TraceView(str(data.get("name", name)), list(data.get("records") or []))
