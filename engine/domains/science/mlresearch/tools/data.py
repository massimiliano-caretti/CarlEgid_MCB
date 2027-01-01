"""The MlDataTool tool."""

from __future__ import annotations

import asyncio
from pathlib import Path


from engine.core.i18n import msg
from engine.tools.framework.base import ToolContext, ToolResult, truncate
from engine.domains.framework.domain_tool import DomainTool
from engine.tools.framework.definition import ToolAnnotations
from engine.tools.framework.operations import operations_input_schema

from engine.domains.science.mlresearch.tools import specs
from engine.domains.science.mlresearch.tools.common import (
    ERRORS,
    MAX_RESULT_CHARS,
    _args,
    _existing,
    _helper_failure,
    _nested,
    _require,
    _result,
)


# --------------------------------------------------------------------------- #
# ml_data
# --------------------------------------------------------------------------- #

async def _split_records(args: dict, context: ToolContext) -> tuple[dict, dict, list[str]]:
    """{split: records}, {split: files}, notes; Arrow / Parquet converted through the helper first."""
    from engine.domains.science.mlresearch import MlHelperError, datasets, run_helper

    explicit = args.get("splits") if isinstance(args.get("splits"), dict) else None
    if explicit:
        explicit = {name: str(_existing(p, context)) for name, p in explicit.items()}
        files = datasets.splits("", explicit)
    else:
        files = datasets.splits(_existing(args.get("path"), context, "dataset"))
    limit = int(args.get("max_records") or datasets.MAX_RECORDS)
    notes: list[str] = []
    out: dict[str, list[dict]] = {}
    arrow = [p for paths in files.values() for p in paths if p.suffix.lower() in datasets.ARROW_SUFFIXES]
    converted: dict[str, Path] = {}
    if arrow:
        problem = _require(context, ["pyarrow"])
        if problem:
            raise ValueError(problem)
        cache = context.workspace / "ml_cache"
        cache.mkdir(parents=True, exist_ok=True)
        try:                                                # the JSONL copies go to the chat's work folder
            answer = await run_helper(context, "to_jsonl", {"paths": [str(p) for p in arrow], "max_rows": limit},
                                      readable=sorted({p.parent for p in arrow}), outputs=cache)
        except MlHelperError as exc:
            raise ValueError(str(exc)) from None
        if not answer.get("ok"):
            raise ValueError(_helper_failure(answer, context).output)
        for item in answer.get("result") or []:
            converted[item["source"]] = Path(item["jsonl"])
            if item["written"] < item["rows"]:
                notes.append(f"{item['source']}: first {item['written']} of {item['rows']} rows read")
    for name, paths in files.items():
        readable = [converted.get(str(p), p) for p in paths]
        out[name] = await asyncio.to_thread(datasets.iter_records, readable, limit)
    return out, files, notes


class MlDataTool(DomainTool):
    name = "ml_data"
    group = "science"
    read_only = True
    path_scope = "file_read"
    reads_external_files = True
    path_arguments = ("path", "splits", "paths")
    description = (
        "Checks ML datasets with CarlEgid's code (deterministic; read-only on the data): leakage (exact duplicates "
        "after case / whitespace normalisation, and near duplicates by MinHash + Jaccard, inside and across the "
        "train / validation / test splits), card (a dataset card as Markdown text: sizes, fields, label balance, "
        "hashes, leakage, licence; save it with write_file), hash (sha256 of the data files, for the registry). "
        "Reads .jsonl / .json / .csv / .tsv / .txt; .parquet / .arrow / .feather (and Hugging Face dataset "
        "folders) are first converted to JSONL in the chat's work folder by the training Python with pyarrow, "
        "sandboxed (pyarrow availability: doctor / capability discovery). Give a folder with train / val / test "
        "files in path, or splits {name: path}. Each operation's arguments: find_tools 'ml_data <operation>'.")
    operations = specs.DATA_SPECS
    input_schema = operations_input_schema(operations, tool_name="ml_data", extra={
        "path": {"type": "string", "description": "Dataset folder (train / val / test files) or one data file"}})
    annotations = ToolAnnotations(idempotent_hint=True, open_world_hint=False)

    def target_paths(self, arguments: dict, context: ToolContext) -> list[Path]:
        return _nested(self, arguments, context, ("path", "splits", "paths"))

    def permission_summary(self, arguments: dict) -> str:
        return msg("Dataset check: {operation} {path}", operation=str(arguments.get("operation") or ""),
                   path=str(arguments.get("path") or ""))

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.science.mlresearch import datasets, registry

        operation = str(arguments.get("operation") or "")
        args = dict(_args(arguments))
        if arguments.get("path") and not args.get("path"):
            args["path"] = arguments["path"]
        await context.status(msg("Dataset: {operation}", operation=operation))
        try:
            if operation == "hash":
                paths = [_existing(p, context) for p in (args.get("paths") or [args.get("path")])]
                return _result("ml_data hash", {"sha256": await asyncio.to_thread(registry.data_hash, paths),
                                                "paths": [str(p) for p in paths]})
            if operation not in ("leakage", "card"):
                return ToolResult.failure("operation: leakage, card or hash")
            records, files, notes = await _split_records(args, context)
            fields = args.get("fields") or None
            leak = await asyncio.to_thread(datasets.leakage, records, fields, bool(args.get("near", True)),
                                           float(args.get("threshold", 0.8)))
            if notes:
                leak["notes"] = notes
            if operation == "leakage":
                return _result("ml_data leakage", leak)
            root = Path(args["path"]) if args.get("path") else None
            licence = datasets.read_licence(_existing(root, context)) if root and _existing(root, context).is_dir() \
                else None
            text = datasets.card(str(args.get("name") or (root.name if root else "dataset")), records, files, leak,
                                 args.get("label"), licence)
            return ToolResult(f"Dataset card — computed by CarlEgid (save it with write_file if the user wants it):"
                              f"\n\n{truncate(text, MAX_RESULT_CHARS)}")
        except ERRORS as exc:
            return ToolResult.failure(f"not computed: {exc}")
