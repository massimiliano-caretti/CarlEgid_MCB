"""
Diagrams: draw.io, Mermaid, PlantUML and Graphviz read, written, converted and drawn (standard library + Pillow;
the real renderers only when installed).

  model.py      Graph / Node / Edge / Cluster / Message (sequence) and the JSON form create_diagram accepts
  mermaid.py    Mermaid flowcharts, sequence, class, ER and state diagrams; ```mermaid blocks of Markdown
  plantuml.py   PlantUML sequence, class, activity and A --> B description diagrams
  dot.py        Graphviz DOT
  drawio.py     draw.io pages (plain and compressed), .drawio.svg / .drawio.png exports; writer with CarlEgid's layout
  formats.py    detection of a file's / text's syntax, reading, writing, the descriptions
  layout.py     CarlEgid's layered layout (Sugiyama style), the sequence layout, draw.io's own positions
  render.py     SVG (light / dark through CSS variables) and PNG (Pillow) drawing of a layout
  renderers.py  Graphviz dot, PlantUML, mermaid-cli when installed (sandboxed); dot as an optional layout engine
  produce.py    a Graph to the requested files + the SVG / PNG preview

The tool layer is engine/tools/media/diagrams.py (create_diagram, and the reading used by inspect_file /
summarize_document / uploads); POST /api/diagrams/render (engine/api/routes/files/diagrams.py) draws a code block of the
canvas panel.
"""

from engine.formats.diagrams.formats import file_format, is_diagram_file
from engine.formats.diagrams.model import DiagramError

__all__ = ["DiagramError", "file_format", "is_diagram_file"]
