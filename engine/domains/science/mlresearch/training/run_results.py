"""
I213 M4: the results of a fine-tuning run as MCP resource links (finetune_read status, and resources/read of
`carlegid mcp-serve`).

  adapter           <run>/adapter/                 the LoRA adapter folder (inode/directory; read = its file list)
  merged_gguf       <run>/**/*.gguf (first found)  the merged / quantised model (E1), never sent: a link only
  metrics           <run>/metrics/run_metrics.json the run's measures
  loss_chart        <run>/metrics/loss.png         the loss curve (loss.svg where matplotlib is missing), drawn at the
                                                   end of the run (run_report.py)
  plan              <run>/plan.json                the job: plan, base model, data, limits, seed
  comparison        <run>/comparison.json|.md      the base / tuned comparison of the evaluation gate (E4), written
                                                   when a gate finishes (run_report.py)
  embedding_model   <run>/model/                   UNS-28: an embedding run's trained model folder
  retrieval         <run>/metrics/retrieval.json   UNS-28: its retrieval measure before / after
  voice             <run>/voice/                   UNS-28: a voice run's trained Piper voice folder

Each link: {"kind", "uri" (file://), "name", "title", "mimeType", "size"}; a small text result (TEXT_INLINE bytes at
most) also carries its "text" (embedded). Model weights are never read into a result or a resource: a link with its
size, the client opens the file at its path (no base64 blobs of models). The structured status carries the links
without text; the MCP result (ToolResult.resources) embeds the small texts.
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.science.mlresearch.training import run_files as files

TEXT_INLINE = 16 * 1024
BLOB_MAX = 8 * 1024 * 1024
WEIGHTS = (".safetensors", ".gguf", ".bin", ".pt", ".pth", ".ckpt", ".onnx", ".npz")
MIME = {".json": "application/json", ".md": "text/markdown", ".txt": "text/plain", ".png": "image/png",
        ".svg": "image/svg+xml",
        ".gguf": "application/octet-stream", ".safetensors": "application/octet-stream", ".jsonl": "application/x-ndjson"}
DIRECTORY = "inode/directory"
TEXT_TYPES = ("application/json", "text/markdown", "text/plain", "application/x-ndjson")


def mime_of(path: Path) -> str:
    return DIRECTORY if path.is_dir() else MIME.get(path.suffix.lower(), "application/octet-stream")


def is_weights(path: Path) -> bool:
    return path.suffix.lower() in WEIGHTS


def _size(path: Path) -> int:
    try:
        return int(files.folder_mb(path) * 1024 * 1024) if path.is_dir() else path.stat().st_size
    except OSError:
        return 0


def _candidates(run_dir: Path) -> list[tuple[str, str, Path | None]]:
    gguf = next(iter(sorted(run_dir.rglob("*.gguf"))), None) if run_dir.is_dir() else None
    comparison = next((path for path in (run_dir / "comparison.json", run_dir / "comparison.md") if path.is_file()),
                      None)
    chart = next((path for path in (run_dir / files.METRICS / "loss.png", run_dir / files.METRICS / "loss.svg")
                  if path.is_file()), None)
    return [("adapter", "LoRA adapter folder", run_dir / files.ADAPTER),
            ("merged_gguf", "Merged GGUF model", gguf),
            ("metrics", "Run metrics", run_dir / files.METRICS / files.RUN_METRICS),
            ("loss_chart", "Loss chart", chart),
            ("plan", "Plan and job", run_dir / files.PLAN),
            ("comparison", "Comparison report", comparison),
            ("embedding_model", "Trained model folder (embedding, or a full fine-tuning)", run_dir / "model"),
            ("retrieval", "Retrieval before / after", run_dir / files.METRICS / "retrieval.json"),
            ("voice", "Trained voice folder", run_dir / "voice")]


def link(kind: str, title: str, path: Path, embed: bool = False) -> dict:
    """One resource link (with `embed`, also the text of a small text file)."""
    mime = mime_of(path)
    size = _size(path)
    item = {"kind": kind, "uri": path.resolve().as_uri(), "name": path.name, "title": title, "mimeType": mime,
            "size": size}
    if embed and mime in TEXT_TYPES and size <= TEXT_INLINE:
        try:
            item["text"] = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            pass
    return item


def results(run_dir: Path, embed: bool = False) -> list[dict]:
    """The run's results that exist now, in the order of the module docstring (`embed`: small texts included)."""
    run_dir = Path(run_dir)
    return [link(kind, title, path, embed) for kind, title, path in _candidates(run_dir)
            if path is not None and path.exists() and not path.is_symlink()]


def result_paths(run_dir: Path) -> set[Path]:
    """The resolved paths of the run's results (what resources/read may open)."""
    return {path.resolve() for _, _, path in _candidates(Path(run_dir))
            if path is not None and path.exists() and not path.is_symlink()}
