"""
The real diagram programs, used when installed: Graphviz `dot`, PlantUML (plantuml.jar through java,
or a `plantuml` command), mermaid-cli (`mmdc`). CarlEgid never installs or downloads them.

Where they are looked for: the configured path (diagrams.dot / diagrams.plantuml_jar / diagrams.mmdc), the PATH,
the extra program folders of the settings (tools.extra_program_dirs, when that setting exists), and the conda
environment `carlegid_tools` in the usual conda / mamba installs (the environment CarlEgid's optional programs are
installed in).

How they run: engine/knowledge/format_programs.run_program — the task sandbox (no network, the file system
read-only except a fresh work folder, the program's own installation folder readable), resource limits and a
timeout. The diagram source is written into the work folder; nothing else of the user is readable. PlantUML runs
with its SANDBOX security profile (no file includes, no URLs) and headless.

Two uses of Graphviz:
  render()        the program's own SVG / PNG of a source in its syntax (faithful rendering of .dot / .gv files);
  dot_layout()    `dot -Tplain` positions for CarlEgid's own drawing of any graph (diagrams.layout_engine:
                  graphviz), so the theme-aware SVG keeps dot's placement.
"""

from __future__ import annotations

import os
import shlex
import shutil
import tempfile
from pathlib import Path

from engine.formats.diagrams.model import DiagramError, Graph

TIMEOUT_S = 60.0
MAX_OUTPUT_BYTES = 64 * 1024 * 1024
CONDA_ROOTS = ("miniforge3", "mambaforge", "miniconda3", "anaconda3", ".conda", "micromamba", ".local/share/mamba")
TOOLS_ENV = "carlegid_tools"
PLANTUML_JARS = ("/usr/share/plantuml/plantuml.jar", "/usr/share/java/plantuml.jar", "/opt/plantuml/plantuml.jar",
                 "/usr/local/share/plantuml/plantuml.jar", "/opt/homebrew/opt/plantuml/libexec/plantuml.jar",
                 "/usr/local/opt/plantuml/libexec/plantuml.jar")
# PlantUML's own sandbox: no !include of files, no URLs. Set as a Java property for plantuml.jar AND as the
# environment variable PlantUML also reads, so a `plantuml` wrapper script (which takes no -D option) is covered too
# (without bubblewrap, on Windows and macOS, it is the only thing between a diagram and the user's files)
PLANTUML_SANDBOX_ENV = {"PLANTUML_SECURITY_PROFILE": "SANDBOX"}
INSTALL = {"dot": "Graphviz (`dot`: apt install graphviz, brew install graphviz, or conda install graphviz)",
           "plantuml": "PlantUML (plantuml.jar with Java, or the plantuml package) and set diagrams.plantuml_jar",
           "mermaid": "mermaid-cli (`mmdc`: npm install -g @mermaid-js/mermaid-cli, it brings a headless Chromium)"}


def program_folders(settings=None) -> list[Path]:
    """Extra folders where optional programs may live: the settings' list, then the carlegid_tools environments."""
    folders: list[Path] = []
    tools = getattr(settings, "tools", None) if settings is not None else None
    extra = getattr(tools, "extra_program_dirs", None) if tools is not None else None
    if isinstance(extra, str):
        extra = [part for part in extra.split(os.pathsep) if part]
    for item in extra or []:
        folders.append(Path(os.path.expanduser(str(item))))
    home = Path.home()
    for root in CONDA_ROOTS:
        folders.append(home / root / "envs" / TOOLS_ENV / "bin")
    conda = os.environ.get("CONDA_EXE")
    if conda:
        folders.append(Path(conda).resolve().parent.parent / "envs" / TOOLS_ENV / "bin")
    return folders


def find_executable(name: str, configured: str = "", settings=None) -> str | None:
    if configured:
        expanded = os.path.expanduser(configured)
        found = shutil.which(expanded) or (expanded if os.path.isfile(expanded) and os.access(expanded, os.X_OK)
                                           else None)
        return found
    found = shutil.which(name)
    if found:
        return found
    for folder in program_folders(settings):
        candidate = folder / name
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def _diagram_settings(settings):
    from engine.core.settings import DiagramsSettings

    return getattr(settings, "diagrams", None) or DiagramsSettings()


def find_dot(settings=None) -> str | None:
    return find_executable("dot", _diagram_settings(settings).dot, settings)


def find_plantuml(settings=None) -> list[str] | None:
    """The command prefix that runs PlantUML: [plantuml] or [java, ..., -jar, plantuml.jar]."""
    config = _diagram_settings(settings)
    jar = os.path.expanduser(config.plantuml_jar) if config.plantuml_jar else ""
    if not jar:
        command = find_executable("plantuml", "", settings)
        if command:
            return [command]
        jar = next((candidate for candidate in PLANTUML_JARS if os.path.isfile(candidate)), "")
    if not jar or not os.path.isfile(jar):
        return None
    java = find_executable("java", "", settings)
    if not java:
        return None
    return [java, "-Djava.awt.headless=true", "-DPLANTUML_SECURITY_PROFILE=SANDBOX", "-jar", jar]


def find_mmdc(settings=None) -> str | None:
    return find_executable("mmdc", _diagram_settings(settings).mmdc, settings)


def available(settings=None) -> dict[str, str | None]:
    """syntax -> the program that renders it here (None: CarlEgid's own drawing)."""
    plantuml = find_plantuml(settings)
    return {"dot": find_dot(settings), "plantuml": plantuml[-1] if plantuml else None, "mermaid": find_mmdc(settings)}


def _readable(executable: str) -> list[Path]:
    """The installation folder of the program (a conda environment: its libraries and plugins too)."""
    real = Path(os.path.realpath(executable)).parent
    return [real.parent if real.name == "bin" else real]


def _run(command: list[str], work: Path, readable: list[Path], extra_env: dict[str, str] | None = None) -> str:
    from engine.formats.common.programs import ConversionFailed, run_program
    from engine.formats.common.safety import UnsafeDocument

    try:
        return run_program(command, work, timeout_s=TIMEOUT_S, readable=readable, max_output_bytes=MAX_OUTPUT_BYTES,
                           extra_env=extra_env)
    except (ConversionFailed, UnsafeDocument) as exc:
        raise DiagramError(str(exc)) from exc


def render(fmt: str, source: str, outputs: dict[str, Path], settings=None) -> list[Path]:
    """Renders `source` (in syntax fmt) with the real program into outputs {"svg": path, "png": path}; DiagramError
    when the program fails, FileNotFoundError when it is not installed."""
    with tempfile.TemporaryDirectory(prefix="carlegid-diagram-") as folder:
        work = Path(folder)
        written: list[Path] = []
        if fmt == "dot":
            program = find_dot(settings)
            if not program:
                raise FileNotFoundError(INSTALL["dot"])
            (work / "in.dot").write_text(source, encoding="utf-8")
            for kind, target in outputs.items():
                _run([program, f"-T{kind}", "in.dot", "-o", f"out.{kind}"], work, _readable(program))
                written.append(_move(work / f"out.{kind}", target))
        elif fmt == "plantuml":
            prefix = find_plantuml(settings)
            if not prefix:
                raise FileNotFoundError(INSTALL["plantuml"])
            (work / "in.puml").write_text(source, encoding="utf-8")
            readable = _readable(prefix[0]) + ([Path(prefix[-1]).parent] if prefix[-1].endswith(".jar") else [])
            for kind, target in outputs.items():
                _run(prefix + [f"-t{kind}", "-nometadata", "in.puml"], work, readable, PLANTUML_SANDBOX_ENV)
                written.append(_move(work / f"in.{kind}", target))
        elif fmt == "mermaid":
            program = find_mmdc(settings)
            if not program:
                raise FileNotFoundError(INSTALL["mermaid"])
            (work / "in.mmd").write_text(source, encoding="utf-8")
            for kind, target in outputs.items():
                _run([program, "-i", "in.mmd", "-o", f"out.{kind}", "-b", "white"], work, _readable(program))
                written.append(_move(work / f"out.{kind}", target))
        else:
            raise FileNotFoundError(f"no program renders {fmt}")
        return written


def _move(produced: Path, target: Path) -> Path:
    if not produced.is_file() or produced.stat().st_size == 0:
        raise DiagramError(f"the program wrote no {produced.suffix} file")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(produced), target)
    return target


# ---------------------------------------------------------------------------
# dot as the layout engine of CarlEgid's drawing
# ---------------------------------------------------------------------------

def _layout_source(graph: Graph) -> tuple[str, dict[str, str]]:
    """A DOT text of fixed-size boxes (CarlEgid's node sizes) and labelled edges, with the names it used."""
    graph.check_nesting()                    # emit() recurses on the groups (review 2026-10-29)
    from engine.formats.diagrams.dot import quote
    from engine.formats.diagrams.layout import FONT_SIZE, node_size

    names = {node_id: f"n{i}" for i, node_id in enumerate(graph.nodes)}
    lines = ["digraph G {", f"rankdir={graph.direction};", "nodesep=0.4; ranksep=0.55;",
             f'node [shape=box, fixedsize=true, label="", fontsize={FONT_SIZE}];',
             f'edge [fontsize={FONT_SIZE}, fontname="Helvetica"];']

    def emit(cluster: str | None) -> None:
        for number, (cid, item) in enumerate(graph.clusters.items()):
            if item.parent == cluster:
                lines.append(f"subgraph cluster_{number} {{ label={quote(item.label or cid)}; margin=12;")
                emit(cid)
                lines.append("}")
        for node_id, node in graph.nodes.items():
            if node.parent == cluster:
                w, h = node_size(node, graph.direction)
                lines.append(f"{names[node_id]} [width={w / 72:.3f}, height={h / 72:.3f}];")
    emit(None)
    for number, edge in enumerate(graph.edges):
        if edge.source in names and edge.target in names:
            label = f", label={quote(edge.label)}" if edge.label else ""
            lines.append(f"{names[edge.source]} -> {names[edge.target]} [id=e{number}{label}];")
    lines.append("}")
    return "\n".join(lines) + "\n", names


def _bezier(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """A polyline along dot's cubic B-spline control points (n = 3k + 1)."""
    if len(points) < 4:
        return points
    result = [points[0]]
    for start in range(0, len(points) - 3, 3):
        p0, p1, p2, p3 = points[start:start + 4]
        for step in range(1, 9):
            t = step / 8
            a, b, c, d = (1 - t) ** 3, 3 * (1 - t) ** 2 * t, 3 * (1 - t) * t * t, t ** 3
            result.append((a * p0[0] + b * p1[0] + c * p2[0] + d * p3[0], a * p0[1] + b * p1[1] + c * p2[1] + d * p3[1]))
    return result


def dot_layout(graph: Graph, settings=None):
    """CarlEgid's Layout with the positions computed by `dot -Tplain`."""
    from engine.formats.diagrams.layout import (Box, Layout, Route, _border_point, _cluster_boxes, _end_label_at, _finish,
                                       text_size)

    program = find_dot(settings)
    if not program:
        raise FileNotFoundError(INSTALL["dot"])
    source, names = _layout_source(graph)
    by_name = {name: node_id for node_id, name in names.items()}
    with tempfile.TemporaryDirectory(prefix="carlegid-diagram-") as folder:
        work = Path(folder)
        (work / "in.dot").write_text(source, encoding="utf-8")
        _run([program, "-Tplain-ext", "in.dot", "-o", "out.txt"], work, _readable(program))
        plain = (work / "out.txt").read_text(encoding="utf-8", errors="replace")
    layout = Layout(0, 0, graph.kind, orthogonal=False)
    height = 0.0
    pending: dict[tuple[str, str], list[int]] = {}
    for number, edge in enumerate(graph.edges):
        if edge.source in names and edge.target in names:
            pending.setdefault((names[edge.source], names[edge.target]), []).append(number)
    for line in plain.splitlines():
        try:
            parts = shlex.split(line)
        except ValueError:
            continue
        if not parts:
            continue
        if parts[0] == "graph":
            height = float(parts[3]) * 72
        elif parts[0] == "node" and parts[1] in by_name:
            x, y, w, h = (float(v) * 72 for v in parts[2:6])
            layout.nodes[by_name[parts[1]]] = Box(x - w / 2, height - y - h / 2, w, h)
        elif parts[0] == "edge":
            tail, head = parts[1].split(":")[0], parts[2].split(":")[0]
            count = int(parts[3])
            points = [(float(parts[4 + 2 * i]) * 72, height - float(parts[5 + 2 * i]) * 72) for i in range(count)]
            numbers = pending.get((tail, head))
            if not numbers:
                continue
            number = numbers.pop(0)
            edge = graph.edges[number]
            label_box = None
            rest = parts[4 + 2 * count:]
            if edge.label and len(rest) >= 3:
                lx, ly = float(rest[1]) * 72, height - float(rest[2]) * 72
                lw, lh = text_size(edge.label)
                label_box = Box(lx - lw / 2 - 4, ly - lh / 2 - 2, lw + 8, lh + 4)
            points = _bezier(points)
            target_box = layout.nodes.get(edge.target)
            if target_box is not None and points:
                points.append(_border_point(target_box, points[-1]))   # dot stops the spline at the arrow's base
            route = Route(points, edge.label, label_box, edge.style, edge.head, edge.tail, edge.head_label,
                          edge.tail_label, index=number)
            if route.head_label:
                route.head_label_at = _end_label_at(route.points, True)
            if route.tail_label:
                route.tail_label_at = _end_label_at(route.points, False)
            layout.routes.append(route)
    if len(layout.nodes) != len(graph.nodes):
        raise DiagramError("dot returned an incomplete layout")
    _cluster_boxes(graph, layout)
    _finish(graph, layout)
    return layout
