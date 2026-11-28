"""
The one facade of Argus that CarlEgid's tools (main_tools.py) and the standalone MCP server (server.py) both call, so the
two entries cannot drift apart:

  service = ArgusService(gateway, config, store, stt=None)
  await service.analyze_text(text, depth=, language=, title=, save=)        -> (report, analysis id | "")
  await service.analyze_audio(path, depth=, language=, quality=, save=)     -> (report, id)
  await service.compare_sources(sources, mode=, depth=, language=, save=)   -> (result, id)
  await service.extract_techniques(text, depth=, language=)                 -> [technique rows]
  service.generate_report(analysis_id, fmt=, language=)                     -> Markdown or JSON text
  service.list_analyses(limit)                                              -> [rows]
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from engine.domains.humanities.argus import audio, compare, render
from engine.domains.humanities.argus.gateway import Gateway
from engine.domains.humanities.argus.pipeline import ArgusConfig, analyse
from engine.domains.humanities.argus.store import AnalysisStore


class ArgusError(ValueError):
    pass


@dataclass
class ArgusService:
    gateway: Gateway | None
    config: ArgusConfig
    store: AnalysisStore
    stt: Any = None

    async def analyze_text(self, text: str, *, depth: str = "full", language: str = "", title: str = "",
                           save: bool = True, source: dict | None = None) -> tuple[dict, str]:
        if not str(text or "").strip():
            raise ArgusError("nothing to analyse: give a text or a text file")
        report = await analyse(text, self.gateway, config=self.config, depth=depth, language=language, title=title,
                               source=source)
        return report, self.store.save(report, "text") if save else ""

    async def analyze_audio(self, path: Path, *, depth: str = "full", language: str = "", quality: str = "auto",
                            speech_language: str | None = None, save: bool = True) -> tuple[dict, str]:
        if self.stt is None:
            raise ArgusError("no speech recogniser is available here")
        report = await audio.analyse_audio(path, self.stt, self.gateway, config=self.config, depth=depth,
                                           language=language, quality=quality, speech_language=speech_language)
        return report, self.store.save(report, "audio") if save else ""

    async def compare_sources(self, sources: list[dict], *, mode: str = "compare", depth: str = "fast",
                              language: str = "", save: bool = True) -> tuple[dict, str]:
        if mode == "opposite":
            if not sources or not str(sources[0].get("text") or "").strip():
                raise ArgusError("the opposite mode needs one text")
            result = await compare.opposite(str(sources[0]["text"]), self.gateway, language=language)
        else:
            result = await compare.compare(sources, self.gateway, config=self.config, depth=depth, language=language)
        return result, self.store.save(result, "comparison" if mode != "opposite" else "opposite") if save else ""

    async def extract_techniques(self, text: str, *, depth: str = "fast", language: str = "") -> list[dict]:
        report, _ = await self.analyze_text(text, depth=depth, language=language, save=False)
        return [{key: row[key] for key in ("id", "technique", "category", "confidence", "confidence_level",
                                           "legitimacy", "quotes")} for row in report["detected_techniques"]]

    def generate_report(self, analysis_id: str, *, fmt: str = "markdown", language: str = "") -> str:
        record = self.store.get(analysis_id)
        if record is None:
            raise ArgusError(f"no saved analysis {analysis_id!r} (argus_report without an id lists them)")
        report = record["report"]
        if fmt == "json":
            return json.dumps(record, ensure_ascii=False, indent=1)
        if "comparison" in report or report.get("mode") == "opposite":
            return comparison_markdown(report)
        if language in ("it", "en") and language != report.get("language"):
            report = dict(report, language=language)              # the headings; the content keeps its language
        return render.markdown(report)

    def list_analyses(self, limit: int = 50) -> list[dict]:
        return self.store.list(limit)


def comparison_markdown(result: dict) -> str:
    """A comparison or an opposite-source reading as Markdown."""
    if result.get("mode") == "opposite":
        view = result.get("view") or {}
        lines = ["# Argus — opposite-source reading", "", f"*{result.get('note', '')}*", ""]
        for key in ("opposite_frame", "steelman"):
            if view.get(key):
                lines += [f"## {key.replace('_', ' ').capitalize()}", view[key], ""]
        for key in ("claims_to_check", "what_the_source_leaves_out"):
            if view.get(key):
                lines += [f"## {key.replace('_', ' ').capitalize()}"] + [f"- {item}" for item in view[key]] + [""]
        return "\n".join(lines)
    comparison = result["comparison"]
    lines = ["# Argus — source comparison", "", "| # | Source | Score | Subtlety | Emotional share | Techniques |",
             "|---|---|---|---|---|---|"]
    for row in comparison["sources"]:
        lines.append(f"| {row['source']} | {row['title']} | {row['score']} | {row['subtlety']} | "
                     f"{row['emotional_share']} | {', '.join(row['techniques'][:8])} |")
    spread = comparison["score_spread"]
    lines += ["", f"Score spread: {spread['max_minus_min']}; shared techniques (Jaccard): {spread['technique_jaccard']}",
              "", "## Computed differences"]
    for row in comparison["computed_differences"]:
        words = ", ".join(f"{w['word']} ({w['z']})" for w in row["distinctive_words"][:6]) or "-"
        lines.append(f"- **#{row['source']}** distinctive words: {words}; names only here: "
                     f"{', '.join(row['names_only_here'][:6]) or '-'}; names others mention, absent here: "
                     f"{', '.join(row['names_absent_here'][:6]) or '-'}")
    view = comparison.get("model_view") or {}
    if view:
        lines += ["", "## Reading", view.get("overview", "")]
        for row in view.get("sources") or []:
            lines.append(f"- **#{row.get('source')}** frame: {row.get('frame', '')}; emphasises: "
                         f"{row.get('emphasises', '')}; omits: {row.get('omits', '')}; tone: {row.get('tone', '')}")
        for key in ("shared_facts", "disputed_points", "reader_advice"):
            if view.get(key):
                lines += ["", f"### {key.replace('_', ' ').capitalize()}"] + [f"- {item}" for item in view[key]]
    return "\n".join(lines) + "\n"
