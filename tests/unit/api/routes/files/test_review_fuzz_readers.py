"""
Fuzz harness over every file reader: each registered tool that reads files (`reads_external_files = True`: the
built-in tools and the domain agents' own and main-loop tools) and every upload describer (the format readers that
describe an attached file) is fed empty, random-byte, truncated, malformed (byte flips, NUL, invalid UTF-8) and
huge-header files of the extensions it names (tests/support/fuzz_corpus.py). Any exception that escapes instead of a clean
ToolResult (or, for a describer, the unchanged info) is a bug, as is a call that does not return in time.

Deterministic (fixed seeds) and small by default; CARLEGID_FUZZ_BUDGET=N (e.g. 5) runs N rounds of cuts / flips per
file, every extension and every action of each tool (a longer local run). Nothing reaches the network or a model:
the services are the isolated test services (conftest.py), actions that would transcribe, run models, look things up
online, render videos or run user code are not fuzzed (they read nothing more than the actions fuzzed here).
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
import threading
import time
import traceback
from pathlib import Path

import pytest

from engine.tools.framework.base import ToolContext, ToolResult
from tests.support.fuzz_corpus import corpus

BUDGET = max(1, int(os.environ.get("CARLEGID_FUZZ_BUDGET", "1") or 1))
LONG = BUDGET > 1
EXTENSIONS_PER_TOOL = 3 if not LONG else 1000
HUGE_BYTES = 256 * 1024 if not LONG else 4 * 1024 * 1024
CALL_SECONDS = 90                       # a reader that has not answered by then is reported as hanging

# Tools not fuzzed, with the reason (they read no hostile file format of their own or cannot run offline / modelless)
SKIPPED_TOOLS = {
    "bio_identify_species": "runs a species-recognition model on the file",
    "history_document_text": "runs OCR / handwriting models on the image",
    "bio_run": "runs a bioinformatics program named by the model",
    "social_run_r": "runs R code",
    "legal_source": "fetches legislation online (local files are read by legislation)",
    "sec_vulns": "runs vulnerability scanners on the system",
    "elx_board": "talks to connected boards",
    "summarize_document": "summarises through the model (its text extraction is the one fuzzed in read_file)",
}
# Actions never fuzzed: models, network, long renders, user code, devices
UNSAFE_ACTIONS = {"transcribe", "count_cells", "count_colonies", "lookup", "interactions", "scan", "verify",
                  "simulate", "pv_simulation", "deseq2", "singlecell", "enrichment", "structure_compare", "render",
                  "deliver", "proxy", "stabilise", "chroma_key", "apply_lut", "match_colour", "grade_lut",
                  "slow_motion", "dialogue_cleanup", "duck_music", "dcp", "video_track", "tracker", "port", "detect",
                  "check_sketch", "run", "titles", "beats", "sync", "frame_stats", "loudness", "cuts", "cut_stats",
                  "rough_cut", "storyboard", "convert", "spectrogram", "waveform", "split_cue", "digitize", "audio",
                  "fringes", "measure", "back_check", "carlegid", "archive", "create", "add", "export",
                  "create_events", "add_events", "create_contacts", "create_invoice", "create_transfer", "write",
                  "save", "stop", "template", "figure", "tree_draw", "plasmid_map", "volcano", "heatmap",
                  "survival_plot", "rebuttal"}
ACTION_KEYS = ("action", "operation", "kind", "format")
EXTRA_EXTENSIONS = ("bin", "txt", "xml", "zip", "csv", "json")
EXTENSION = re.compile(r"\.([a-z0-9]{2,6})\b")


def reader_tools() -> dict:
    """Every tool that reads files: the registry's and the domain agents' (own and main-loop) tools."""
    from engine.domains.framework import registry
    from engine.tools.framework.registry import default_tools

    tools = {tool.name: tool for tool in default_tools()}
    for agent in registry.all_agents():
        for factory in (*agent.agent_tools, *agent.main_tools):
            tool = factory()
            tools.setdefault(tool.name, tool)
    return {name: tool for name, tool in sorted(tools.items()) if tool.reads_external_files}


READERS = reader_tools()


def seed_of(*parts: str) -> int:
    return int.from_bytes(hashlib.sha256("|".join(parts).encode()).digest()[:8], "big")


def extensions_of(tool) -> list[str]:
    """The extensions a tool names in its description and schema, then a few generic ones."""
    import json

    text = (tool.description + " " + json.dumps(tool.input_schema)).lower()
    named = sorted(set(EXTENSION.findall(text)) - {"py", "org", "com", "it"})
    named = [ext for ext in named if not ext.isdigit()]
    chosen = named[:EXTENSIONS_PER_TOOL] if LONG else sorted(named, key=lambda e: seed_of(tool.name, e))[:EXTENSIONS_PER_TOOL]
    return chosen + [ext for ext in EXTRA_EXTENSIONS[: 6 if LONG else 2] if ext not in chosen]


def filler(schema: dict):
    kind = schema.get("type")
    if schema.get("enum"):
        return schema["enum"][0]
    return {"string": "1", "integer": 1, "number": 1, "boolean": False, "array": [], "object": {}}.get(kind, "1")


def argument_variants(tool) -> list[dict]:
    """
    The calls to make for one file: one per safe value of the tool's action-like enum (action / operation / kind /
    format), the path in every path argument the schema has, the other required arguments filled with neutral values.
    """
    properties = tool.input_schema.get("properties", {})
    required = tool.input_schema.get("required") or []
    paths = [name for name in tool.path_arguments if name in properties]
    if not paths:
        return []
    base = {name: filler(properties[name]) for name in required if name not in paths}
    action_key = next((key for key in ACTION_KEYS if properties.get(key, {}).get("enum")), None)
    values = [None]
    if action_key:
        values = [value for value in properties[action_key]["enum"] if value not in UNSAFE_ACTIONS]
    variants = []
    for value in values:
        arguments = dict(base)
        if value is not None:
            arguments[action_key] = value
        variants.append(arguments)
    return variants


def with_path(tool, arguments: dict, path: Path) -> dict:
    properties = tool.input_schema.get("properties", {})
    call = dict(arguments)
    for name in (n for n in tool.path_arguments if n in properties):
        call[name] = [str(path)] if properties[name].get("type") == "array" else str(path)
        break                                   # the first path argument: the file the tool reads
    return call


def run_bounded(coroutine_factory, seconds: float):
    """Runs a coroutine in its own thread and loop: (result, exception, timed_out)."""
    box: dict = {}

    def target():
        try:
            box["result"] = asyncio.run(coroutine_factory())
        except BaseException as exc:            # noqa: BLE001 - everything that escapes is the finding
            box["error"] = exc

    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    thread.join(seconds)
    return box.get("result"), box.get("error"), thread.is_alive()


def where(error: BaseException) -> str:
    """The deepest frame of CarlEgid's own code in the traceback: where the fix belongs."""
    frames = [frame for frame in traceback.extract_tb(error.__traceback__) if "/engine/" in frame.filename]
    if not frames:
        return "?"
    frame = frames[-1]
    return f"{frame.filename.split('/engine/', 1)[1]}:{frame.lineno}"


async def _quiet(event):
    return None


@pytest.fixture()
def project(services, tmp_path):
    folder = tmp_path / "proj"
    folder.mkdir()
    conversation_id = services.conversations.create_conversation()["id"]
    context = ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=_quiet,
                          project_root=folder)
    return folder, context


def test_every_reader_is_fuzzed_or_skipped_with_a_reason():
    assert len(READERS) >= 40
    unknown = set(SKIPPED_TOOLS) - set(READERS)
    assert not unknown, f"skipped tools that are no longer readers: {unknown}"
    no_calls = [name for name, tool in READERS.items() if name not in SKIPPED_TOOLS and not argument_variants(tool)]
    # a reader without a path argument in its schema reads its files through another argument: it must be listed
    assert set(no_calls) <= {"academic_matrix", "bio_analysis", "bio_export", "bio_lab", "bio_quick", "bio_stats",
                             "film_timecode", "social_modules"}, no_calls


@pytest.mark.parametrize("name", [n for n in READERS if n not in SKIPPED_TOOLS])
def test_reader_survives_hostile_files(name, project):
    tool = READERS[name]
    folder, context = project
    variants = argument_variants(tool)
    if not variants:
        pytest.skip("no path argument")
    failures = []
    started = time.monotonic()
    for ext in extensions_of(tool):
        for index, (label, data) in enumerate(corpus(ext, seed_of(name, ext), BUDGET, HUGE_BYTES)):
            path = folder / f"fuzz_{label}.{ext}"
            path.write_bytes(data)
            # every action in the long run; one per file (round robin, deterministic) in the default run
            chosen = variants if LONG else [variants[(seed_of(name, ext) + index) % len(variants)]]
            for arguments in chosen:
                call = with_path(tool, arguments, path)
                result, error, hung = run_bounded(lambda: tool.run(call, context), CALL_SECONDS)
                if hung:
                    failures.append(f"{label}.{ext} {arguments}: no answer in {CALL_SECONDS} s")
                elif error is not None:
                    failures.append(f"{label}.{ext} {arguments}: {type(error).__name__}: {str(error)[:200]}"
                                    f" (at {where(error)})")
                elif not isinstance(result, ToolResult):
                    failures.append(f"{label}.{ext} {arguments}: returned {type(result).__name__}, not a ToolResult")
            path.unlink(missing_ok=True)
    assert not failures, f"{name}: {len(failures)} crash(es):\n" + "\n".join(failures[:20])
    assert time.monotonic() - started < (600 if not LONG else 7200)


DESCRIBER_EXTENSIONS = ("stl", "obj", "3mf", "gcode", "mid", "gpx", "kml", "kmz", "geojson", "shp", "fzz", "musicxml",
                        "mscz", "db", "sqlite", "dxf", "step", "ics", "vcf", "eml", "mbox", "puml", "mmd", "dot", "edf",
                        "xml", "p7m", "csv", "ofx", "qif", "svg", "psd", "akn", "mp3", "flac", "wav", "dcm", "nii",
                        "fits", "pdf", "docx", "aup3", "gp", "gpx")


def test_upload_describers_survive_hostile_files(services):
    """The one-line describers of uploaded files never raise: a damaged file keeps no description."""
    from engine.api.routes.files.files import upload_describers

    conversation_id = services.conversations.create_conversation()["id"]
    failures = []
    for ext in DESCRIBER_EXTENSIONS:
        for label, data in corpus(ext, seed_of("describe", ext), BUDGET, HUGE_BYTES):
            info = services.files.save_bytes(conversation_id, f"fuzz_{label}.{ext}", data, origin="upload")
            for describe in upload_describers():
                result, error, hung = run_bounded(lambda: describe(services, info), CALL_SECONDS)
                if hung:
                    failures.append(f"{describe.__name__} {label}.{ext}: no answer in {CALL_SECONDS} s")
                elif error is not None:
                    failures.append(f"{describe.__name__} {label}.{ext}: {type(error).__name__}: {str(error)[:200]}"
                                    f" (at {where(error)})")
                elif isinstance(result, dict):
                    info = result
    assert not failures, "\n".join(failures[:30])


def test_the_corpus_is_deterministic():
    first = corpus("docx", 7, 2, 1024)
    assert first == corpus("docx", 7, 2, 1024)
    assert {label for label, _ in first} >= {"empty", "random", "truncated0", "malformed0", "huge_header"}
    assert first != corpus("docx", 8, 2, 1024)
