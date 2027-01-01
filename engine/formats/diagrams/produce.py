"""
From a Graph to files: the requested syntaxes (Mermaid, PlantUML, DOT, draw.io, JSON) and the SVG + PNG preview.

The preview is CarlEgid's own drawing (layout.py + render.py; with diagrams.layout_engine: graphviz, dot's positions
drawn by CarlEgid) unless diagrams.renderer is auto and the diagram's own syntax has its real program here
(renderers.py): then that program draws the SVG and the PNG (a failure falls back to CarlEgid's
drawing, and the result says so). Files go into the given folder and never overwrite: name_2, name_3...
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.diagrams import renderers
from engine.formats.diagrams.formats import EXTENSIONS, write_text
from engine.formats.diagrams.layout import Layout, layout_graph
from engine.formats.diagrams.model import DiagramError, Graph
from engine.formats.diagrams.render import to_png, to_svg
from engine.storage.output_names import free_file

TEXT_FORMATS = ("mermaid", "plantuml", "dot", "drawio", "json")
IMAGE_FORMATS = ("svg", "png")
PROGRAM_NAMES = {"dot": "Graphviz dot", "plantuml": "PlantUML", "mermaid": "mermaid-cli"}


@dataclass
class Produced:
    files: list[Path] = field(default_factory=list)
    svg: Path | None = None
    png: Path | None = None
    sources: dict[str, Path] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    drawn_by: str = "CarlEgid's layout"


def settings_of(settings):
    from engine.core.settings import DiagramsSettings

    return getattr(settings, "diagrams", None) or DiagramsSettings()


def free_target(folder: Path, stem: str, suffix: str) -> Path:
    """folder/<stem><suffix>, or <stem>_2... when it exists: an earlier result is never overwritten."""
    return free_file(folder, stem, suffix, mkdir=False)


def build_layout(graph: Graph, settings=None) -> tuple[Layout, str]:
    """CarlEgid's layout of the graph (dot's positions with layout_engine graphviz) and a note when it fell back."""
    config = settings_of(settings)
    orthogonal = str(config.edges).lower() != "straight"
    if str(config.layout_engine).lower() == "graphviz" and graph.kind != "sequence" and not (
            graph.nodes and all(n.geometry for n in graph.nodes.values())):
        try:
            return renderers.dot_layout(graph, settings), "dot"
        except FileNotFoundError:
            return layout_graph(graph, orthogonal), "layout_engine is graphviz but dot is not installed: CarlEgid's layout used"
        except DiagramError as exc:
            return layout_graph(graph, orthogonal), f"dot layout failed ({exc}): CarlEgid's layout used"
    return layout_graph(graph, orthogonal), ""


def produce(graph: Graph, folder: Path, stem: str, formats: list[str], settings=None,
            source_format: str = "", source_text: str = "") -> Produced:
    """Writes the formats (text syntaxes, svg, png) of the graph into folder."""
    config = settings_of(settings)
    folder.mkdir(parents=True, exist_ok=True)
    result = Produced()
    layout, note = build_layout(graph, settings)
    if note == "dot":
        result.drawn_by = "CarlEgid's drawing with Graphviz dot's layout"
    elif note:
        result.notes.append(note)
    if layout.note:
        result.notes.append(layout.note)
    texts: dict[str, str] = {}
    for fmt in formats:
        if fmt in TEXT_FORMATS and fmt not in result.sources:
            text = write_text(graph, fmt, layout if fmt == "drawio" else None)
            texts[fmt] = text
            target = free_target(folder, stem, ".json" if fmt == "json" else EXTENSIONS[fmt])
            target.write_text(text, encoding="utf-8")
            result.sources[fmt] = target
            result.files.append(target)
    wanted = [kind for kind in IMAGE_FORMATS if kind in formats]
    if not wanted:
        return result
    # the real program of the diagram's own syntax, when installed and allowed
    program_format = source_format if source_format in PROGRAM_NAMES else next(
        (fmt for fmt in formats if fmt in PROGRAM_NAMES), "")
    if str(config.renderer).lower() == "auto" and program_format:
        text = source_text if source_format == program_format and source_text else texts.get(program_format) or \
            write_text(graph, program_format)
        targets = {kind: free_target(folder, stem, f".{kind}") for kind in wanted}
        try:
            renderers.render(program_format, text, targets, settings)
            result.svg, result.png = targets.get("svg"), targets.get("png")
            result.files += [targets[kind] for kind in wanted]
            result.drawn_by = PROGRAM_NAMES[program_format]
            return result
        except FileNotFoundError:
            pass                                     # not installed: CarlEgid's drawing
        except (DiagramError, OSError) as exc:
            result.notes.append(f"{PROGRAM_NAMES[program_format]} could not draw it ({exc}): CarlEgid's drawing used")
    if "svg" in wanted:
        result.svg = free_target(folder, stem, ".svg")
        result.svg.write_text(to_svg(graph, layout), encoding="utf-8")
        result.files.append(result.svg)
    if "png" in wanted:
        result.png = to_png(graph, layout, free_target(folder, stem, ".png"), str(config.png_theme).lower(),
                            max_px=int(config.png_max_px or 4000))
        result.files.append(result.png)
    return result


def renderer_line(settings=None) -> str:
    """Which real programs this computer has, for the tool results."""
    found = renderers.available(settings)
    have = [PROGRAM_NAMES[k] for k, v in found.items() if v]
    missing = [PROGRAM_NAMES[k] for k, v in found.items() if not v]
    text = f"Real renderers here: {', '.join(have) if have else 'none'}"
    if missing:
        text += f" (not installed: {', '.join(missing)} — CarlEgid draws those itself)"
    return text + "."
