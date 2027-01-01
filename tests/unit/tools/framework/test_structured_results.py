"""
Structured results, first wave (AR-8): math (compute), search_code and find_files (hit lists), query_sqlite (database /
query), hardware_sensors (diagnostics) advertise an output schema (the MCP outputSchema), so EVERY success path must
carry a conforming structured payload: each path below is run and checked with validation.check_structured in strict
mode (as the MCP server does) and against the schema with jsonschema, after a JSON round trip (no NaN, no bytes). The
schema never reaches the model: function_tool() is unchanged.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from types import SimpleNamespace

import jsonschema
import pytest

from engine.tools.code import math as math_tool
from engine.tools.code.math import MathTool
from engine.tools.desktop import hardware_sensors
from engine.tools.desktop.hardware_sensors import HardwareSensorsTool
from engine.tools.files import search
from engine.tools.files.search import FindFilesTool, SearchCodeTool
from engine.tools.files.sqlite import QuerySqliteTool
from engine.tools.framework.base import ToolContext
from engine.tools.framework.definition import function_tool
from engine.tools.framework.validation import OUTPUT_STRICT, check_structured
from tests.unit.tools.code.test_tools_math import SYMPY_PY, helper

WAVE = (MathTool, SearchCodeTool, FindFilesTool, QuerySqliteTool, HardwareSensorsTool)


def make_context(services, **extra) -> ToolContext:
    async def emit(event):
        return None

    return ToolContext(conversation_id="structured-chat", model_name="m", services=services, emit=emit, **extra)


def conforms(tool, result) -> dict:
    """The result is a success whose structured payload passes the strict check and the schema; returns it."""
    assert result.ok, result.output
    assert isinstance(result.structured, dict), f"{tool.name}: a success without its structured result"
    payload = json.loads(json.dumps(result.structured, allow_nan=False))
    jsonschema.Draft202012Validator(tool.definition().output_schema).validate(payload)
    checked = check_structured(tool, result, OUTPUT_STRICT)
    assert checked is result and checked.ok and checked.structured is not None
    return payload


def run(tool, arguments: dict, context):
    return asyncio.run(tool.run(arguments, context))


def test_the_wave_advertises_output_schemas_the_model_never_sees():
    for kind in WAVE:
        definition = kind().definition()
        assert definition.output_schema["type"] == "object" and definition.output_schema["required"]
        assert "outputSchema" in definition.to_mcp()
        jsonschema.Draft202012Validator.check_schema(dict(definition.output_schema))
        assert "outputSchema" not in json.dumps(function_tool(definition))
        assert set(function_tool(definition)["function"]) == {"name", "description", "parameters"}


# --------------------------------------------------------------------------- #
# find_files
# --------------------------------------------------------------------------- #

def test_find_files_every_success_path(services, tmp_path, monkeypatch):
    tool, context = FindFilesTool(), make_context(services)
    for name in ("a.py", "b.py", "c.txt", "sub/d.py"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("x\n", encoding="utf-8")
    found = conforms(tool, run(tool, {"pattern": "**/*.py", "path": str(tmp_path)}, context))
    assert found["total"] == 3 and sorted(found["files"]) == ["a.py", "b.py", "sub/d.py"]
    assert found["root"] == str(tmp_path) and found["over_limit"] is False
    none = conforms(tool, run(tool, {"pattern": "*.rs", "path": str(tmp_path)}, context))
    assert none["total"] == 0 and none["files"] == []
    monkeypatch.setattr(search, "MAX_FILES_COLLECTED", 2)
    monkeypatch.setattr(search, "MAX_FILES_LISTED", 1)
    capped = conforms(tool, run(tool, {"pattern": "**/*", "path": str(tmp_path)}, context))
    assert capped["over_limit"] is True and len(capped["files"]) == 1 and capped["total"] == 3
    assert not run(tool, {"path": str(tmp_path / "missing")}, context).ok


# --------------------------------------------------------------------------- #
# search_code
# --------------------------------------------------------------------------- #

@pytest.fixture()
def code_folder(tmp_path):
    folder = tmp_path / "code"                     # tmp_path itself holds the isolated settings and data
    (folder / "pkg").mkdir(parents=True)
    (folder / "pkg" / "prices.py").write_text("def round_price(x):\n    # the price, rounded to cents\n    return round(x, 2)\n"
                                              "\nTOTAL = 1\n",
                                              encoding="utf-8")
    (folder / "odd:7:name.py").write_text("price = 3\n", encoding="utf-8")         # ":<digits>:" in a file name
    return folder


@pytest.mark.parametrize("ripgrep", [True, False], ids=["ripgrep", "python"])
def test_search_code_every_text_mode(services, code_folder, monkeypatch, ripgrep):
    if ripgrep and search.ripgrep_executable() is None:
        pytest.skip("ripgrep not installed")
    if not ripgrep:
        monkeypatch.setattr(search, "ripgrep_executable", lambda: None)
    tool, context = SearchCodeTool(), make_context(services)
    root = str(code_folder)
    content = conforms(tool, run(tool, {"pattern": "price", "path": root}, context))
    assert content["mode"] == "content" and content["total"] == 3
    assert {(hit["path"], hit["line"]) for hit in content["matches"]} == {("pkg/prices.py", 1), ("pkg/prices.py", 2),
                                                                          ("odd:7:name.py", 1)}
    assert next(hit for hit in content["matches"] if hit["path"] == "odd:7:name.py")["text"] == "price = 3"
    around = conforms(tool, run(tool, {"pattern": "return", "path": root, "context_lines": 1}, context))
    assert [(hit["path"], hit["line"]) for hit in around["matches"]] == [("pkg/prices.py", 3)]   # context lines skipped
    assert around["total"] >= 3
    files = conforms(tool, run(tool, {"pattern": "price", "path": root, "mode": "files"}, context))
    assert sorted(hit["path"] for hit in files["matches"]) == ["odd:7:name.py", "pkg/prices.py"]
    counts = conforms(tool, run(tool, {"pattern": "price", "path": root, "mode": "count"}, context))
    assert sorted((hit["path"], hit["count"]) for hit in counts["matches"]) == [("odd:7:name.py", 1),
                                                                                ("pkg/prices.py", 2)]
    single = str(code_folder / "pkg" / "prices.py")
    one = conforms(tool, run(tool, {"pattern": "round", "path": single}, context))
    assert [(hit["path"], hit["line"]) for hit in one["matches"]] == [("prices.py", 1), ("prices.py", 2),
                                                                      ("prices.py", 3)]
    one_count = conforms(tool, run(tool, {"pattern": "round", "path": single, "mode": "count"}, context))
    assert one_count["matches"] == [{"path": "prices.py", "count": 3}]
    one_file = conforms(tool, run(tool, {"pattern": "round", "path": single, "mode": "files"}, context))
    assert one_file["matches"] == [{"path": "prices.py"}]
    nothing = conforms(tool, run(tool, {"pattern": "zzz_absent", "path": root}, context))
    assert nothing == {"root": root, "mode": "content", "total": 0, "matches": []}
    assert not run(tool, {"pattern": "(", "path": root}, context).ok


def test_search_code_semantic_paths(services, code_folder, monkeypatch):
    from engine.coding.repo_index import semantic

    tool = SearchCodeTool()
    root = str(code_folder)
    words = conforms(tool, run(tool, {"pattern": "where is the price rounded", "path": root, "mode": "semantic"},
                               make_context(services)))
    assert words["mode"] == "words" and words["total"] == 2
    assert {(hit["path"], hit["line"], hit["count"]) for hit in words["matches"]} == {("odd:7:name.py", 1, 1),
                                                                                      ("pkg/prices.py", 2, 1)}
    empty = conforms(tool, run(tool, {"pattern": "zebra giraffe walrus", "path": root, "mode": "semantic"},
                               make_context(services)))
    assert empty == {"root": root, "mode": "words", "total": 0, "matches": []}

    async def hits(services_, project, text, limit=20, under=""):
        return [semantic.ChunkHit("pkg/prices.py", 1, 3, "round_price", "function", 0.87654)]

    monkeypatch.setattr(semantic, "query", hits)
    project = make_context(services, project_root=code_folder)
    fused = conforms(tool, run(tool, {"pattern": "where is the price rounded", "path": root, "mode": "semantic"},
                               project))
    assert fused["mode"] == "semantic" and fused["matches"][0] == {
        "path": "pkg/prices.py", "line": 1, "end_line": 3, "text": "def round_price(x):", "name": "round_price",
        "score": 0.8765, "sources": "meaning + words"}

    async def no_hits(*args, **kwargs):
        return []

    monkeypatch.setattr(semantic, "query", no_hits)
    nothing = conforms(tool, run(tool, {"pattern": "zebra giraffe walrus", "path": root, "mode": "semantic"},
                                 project))
    assert nothing == {"root": root, "mode": "semantic", "total": 0, "matches": []}


# --------------------------------------------------------------------------- #
# query_sqlite
# --------------------------------------------------------------------------- #

def test_query_sqlite_every_success_path(services, tmp_path):
    database = tmp_path / "shop.db"
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT, price REAL, picture BLOB)")
        connection.execute("CREATE VIEW cheap AS SELECT name FROM items WHERE price < 2")
        connection.executemany("INSERT INTO items VALUES (?, ?, ?, ?)",
                               [(1, "apple", 1.5, b"\x00\x01"), (2, "pear", None, None), (3, "fig", 2.0, None)])
    connection.close()
    tool, context = QuerySqliteTool(), make_context(services)
    described = conforms(tool, run(tool, {"path": str(database)}, context))
    assert described["kind"] == "describe" and described["database"] == str(database)
    tables = {table["name"]: table for table in described["tables"]}
    assert tables["items"]["columns"] == ["id", "name", "price", "picture"] and tables["items"]["rows"] == 3
    assert tables["cheap"]["kind"] == "view"
    rows = conforms(tool, run(tool, {"path": str(database), "sql": "SELECT * FROM items ORDER BY id"}, context))
    assert rows["columns"] == ["id", "name", "price", "picture"] and rows["row_count"] == 3 and rows["more"] is False
    assert rows["rows"] == [[1, "apple", 1.5, "<blob 2 bytes>"], [2, "pear", None, None], [3, "fig", 2.0, None]]
    limited = conforms(tool, run(tool, {"path": str(database), "sql": "SELECT id FROM items", "max_rows": 1}, context))
    assert limited["rows"] == [[1]] and limited["more"] is True
    empty = conforms(tool, run(tool, {"path": str(database), "sql": "SELECT name FROM items WHERE 0"}, context))
    assert empty["columns"] == ["name"] and empty["rows"] == [] and empty["row_count"] == 0
    exported = conforms(tool, run(tool, {"path": str(database), "sql": "SELECT name FROM items", "export_csv": True},
                                  context))
    assert exported["csv"].endswith(".csv") and exported["row_count"] == 3
    assert not run(tool, {"path": str(database), "sql": "DELETE FROM items"}, context).ok


def test_inspect_file_keeps_text_only(services, tmp_path):
    """inspect_sqlite is shared with inspect_file / summarize_document: no structured payload there."""
    from engine.tools.files.sqlite import inspect_sqlite

    database = tmp_path / "a.db"
    sqlite3.connect(database).execute("CREATE TABLE t (x)").connection.close()
    assert asyncio.run(inspect_sqlite(database, make_context(services))).structured is None


# --------------------------------------------------------------------------- #
# math
# --------------------------------------------------------------------------- #

SOLVED = {"ok": True, "status": "solved", "result_latex": r"x \in \{2, 3\}", "result_text": "x = 2; x = 3",
          "steps": [{"text": "Factor", "latex": "(x-2)(x-3)=0"}],
          "checks": [{"solution": "x = 2", "outcome": "exact", "details": ["residual 0"]},
                     {"solution": "x = 3", "outcome": "exact", "details": ["residual 0"]}],
          "warnings": [], "decimals": ["2.0", "3.0"], "method": "solveset"}
CONVERTED = {"ok": True, "status": "computed", "result_latex": "60 mph = 96.56 km/h", "result_text": "60 mph = 96.56 km/h",
             "steps": [{"text": "Dimension", "latex": ""}],
             "checks": [{"solution": "converted back", "outcome": "numeric", "details": ["relative difference 0"]}],
             "warnings": []}
NUMERIC = {"ok": True, "status": "numeric", "result_latex": "0.746824", "result_text": "0.746824", "steps": [],
           "checks": [], "warnings": ["no closed form: the value is numeric (quadrature)"], "decimals": [0.746824]}


@pytest.mark.parametrize("answer", [SOLVED, CONVERTED, NUMERIC], ids=["solve", "convert_units", "numeric"])
def test_math_success_paths(services, monkeypatch, answer):
    async def computed(self, request, context, timeout_s):
        return answer, ""

    monkeypatch.setattr(MathTool, "_compute", computed)
    tool = MathTool()
    payload = conforms(tool, run(tool, {"operation": "solve", "expression": "x^2-5x+6=0"}, make_context(services)))
    assert payload["result"] == answer["result_text"] and payload["verified"] is True
    assert payload["decimals"] == [str(value) for value in answer.get("decimals", [])]


def test_math_failed_check_is_not_a_success(services, monkeypatch):
    async def computed(self, request, context, timeout_s):
        return {**SOLVED, "status": "check_failed"}, ""

    monkeypatch.setattr(MathTool, "_compute", computed)
    result = run(MathTool(), {"operation": "simplify", "expression": "x"}, make_context(services))
    assert not result.ok and result.structured["verified"] is False       # isError over MCP: no structuredContent


REQUESTS = [
    {"operation": "solve", "equations": ["x^2 - 5x + 6 = 0"]},
    {"operation": "solve", "equations": ["x + y = 10", "x - y = 2"]},
    {"operation": "solve", "expression": "sqrt(x) = x - 2"},                      # an extraneous root rejected
    {"operation": "solve", "expression": "x^2 + 1 = 0"},                          # no real solution
    {"operation": "solve", "expression": "cos(x) = x", "numeric": True, "guess": 0.5},
    {"operation": "evaluate", "expression": "x^2 + 1", "substitutions": {"x": "3"}},
    {"operation": "simplify", "expression": "sin(x)^2 + cos(x)^2"},
    {"operation": "expand", "expression": "(x+1)^3"},
    {"operation": "factor", "expression": "x^2 - 1"},
    {"operation": "differentiate", "expression": "x^3", "order": 2},
    {"operation": "integrate", "expression": "x^2"},
    {"operation": "integrate", "expression": "exp(-x^2)", "lower": "0", "upper": "1"},
    {"operation": "limit", "expression": "sin(x)/x", "point": "0"},
    {"operation": "series", "expression": "exp(x)", "order": 4},
    {"operation": "convert_units", "quantity": "60 mile/hour", "to": "km/h"},
]


@pytest.mark.skipif(SYMPY_PY is None, reason="no Python with sympy and pint")
def test_math_every_operation_of_the_real_helper_gives_a_conforming_record():
    validator = jsonschema.Draft202012Validator(math_tool.OUTPUT_SCHEMA)
    for request in REQUESTS:
        answer = helper({"digits": 12, **request})
        assert answer["ok"], (request, answer)
        validator.validate(json.loads(json.dumps(math_tool.answer_record(answer, request["operation"]),
                                                 allow_nan=False)))


# --------------------------------------------------------------------------- #
# hardware_sensors
# --------------------------------------------------------------------------- #

CHIPS = [{"chip": "nvme", "kind": "Disk", "sensors": [("Composite", 45.0, 82.0)]},
         {"chip": "coretemp", "kind": "CPU", "sensors": [("Package id 0", 97.0, 100.0), ("Core 0", 60.0, None)]}]
GPU = [{"index": "0", "name": "GeForce RTX", "temp": 50.0, "load": 10.0, "memory_used": 100.0, "memory_total": 8192.0,
        "power": None, "fan": None}]


def _platform(monkeypatch, name: str, chips=(), zones=(), gpus=None, mac_limit=None):
    monkeypatch.setattr(hardware_sensors, "sys", SimpleNamespace(platform=name))
    monkeypatch.setattr(hardware_sensors, "hwmon_readings", lambda: list(chips))
    monkeypatch.setattr(hardware_sensors, "thermal_zone_readings", lambda: [])

    async def windows():
        return list(zones)

    async def mac():
        return mac_limit

    async def nvidia():
        return gpus

    monkeypatch.setattr(hardware_sensors, "windows_zone_readings", windows)
    monkeypatch.setattr(hardware_sensors, "mac_speed_limit", mac)
    monkeypatch.setattr(hardware_sensors, "nvidia_readings", nvidia)
    monkeypatch.setattr(hardware_sensors.shutil, "which", lambda name: "/usr/bin/" + name if gpus is not False else None)


def test_hardware_sensors_every_success_path(services, monkeypatch):
    tool, context = HardwareSensorsTool(), make_context(services)
    _platform(monkeypatch, "linux", chips=CHIPS, gpus=GPU)
    linux = conforms(tool, run(tool, {}, context))
    assert [item["label"] for item in linux["sensors"]] == ["Package id 0", "Core 0", "Composite"]   # CPU first
    assert linux["hot"] is True and linux["sensors"][0]["hot"] is True and linux["sensors"][1]["limit"] is None
    assert linux["gpus"] == [{"index": "0", "name": "NVIDIA GeForce RTX", "celsius": 50.0, "load_percent": 10.0,
                              "memory_used_mib": 100.0, "memory_total_mib": 8192.0, "power_w": None,
                              "fan_percent": None, "hot": False}]
    _platform(monkeypatch, "linux", chips=CHIPS[:1], gpus=None)                # nvidia-smi does not answer
    quiet = conforms(tool, run(tool, {}, context))
    assert quiet["hot"] is False and quiet["gpus"] == [] and "does not answer" in quiet["notes"][0]
    _platform(monkeypatch, "darwin", gpus=False, mac_limit=100)
    mac = conforms(tool, run(tool, {}, context))
    assert mac["sensors"] == [] and mac["notes"][0] == "CPU: thermal state not throttled"
    _platform(monkeypatch, "win32", zones=[{"chip": "ACPI", "kind": "Other", "sensors": [("TZ00", 41.0, None)]}],
              gpus=False)
    windows = conforms(tool, run(tool, {}, context))
    assert windows["sensors"][0]["label"] == "TZ00" and windows["notes"] == []
    _platform(monkeypatch, "win32", gpus=False)
    no_rights = conforms(tool, run(tool, {}, context))
    assert no_rights["sensors"] == [] and "administrator" in no_rights["notes"][0]
    _platform(monkeypatch, "linux", gpus=False)
    assert not run(tool, {}, context).ok
