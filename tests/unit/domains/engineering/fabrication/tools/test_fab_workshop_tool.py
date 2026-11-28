"""
L5.3c - the fab_workshop tool (engine/domains/engineering/fabrication/tools/workshop.py) end to end on a tmp data
folder: machines set / removed, where a machine's API key goes (never stored by the tool), the filament / resin
inventory with its warnings, the maintenance calendar (due by days and by machine hours), the CNC tool library and
its LinuxCNC tool table (a new file each time), and the error texts of wrong arguments.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from engine.domains.engineering.fabrication import workshop
from engine.domains.engineering.fabrication.tools.workshop import WORKSHOP_ACTIONS, WORKSHOP_SPECS, FabWorkshopTool


@pytest.fixture
def context(tmp_path, monkeypatch):
    monkeypatch.delenv("CARLEGID_FAB_ENDER_3_KEY", raising=False)
    settings = SimpleNamespace(paths=SimpleNamespace(data_dir=str(tmp_path / "data")))
    return SimpleNamespace(services=SimpleNamespace(settings=settings), user_id="max", workspace=tmp_path / "ws")


def call(context, **arguments):
    result = asyncio.run(FabWorkshopTool().run(arguments, context))
    return result, (json.loads(result.output) if result.ok else None)


def stored(context) -> dict:
    return workshop.load(workshop.path_for(context.services.settings.paths.data_dir, "max"))


def test_every_action_has_its_spec():
    assert set(WORKSHOP_SPECS) == set(WORKSHOP_ACTIONS)


def test_empty_workshop_and_machines(context):
    _, data = call(context)
    assert data == {"machines": [], "inventory": [], "maintenance": []}
    _, saved = call(context, action="set_machine", name="Ender 3",
                    machine={"kind": "fdm", "size_mm": [220, 220, 250], "nozzle_mm": 0.4})
    assert saved["saved"]["name"] == "Ender 3" and saved["saved"]["kind"] == "fdm"
    assert stored(context)["machines"][0]["size_mm"] == [220, 220, 250]
    _, removed = call(context, action="remove_machine", name="Ender 3")
    assert removed == {"removed": True} and stored(context)["machines"] == []
    assert call(context, action="remove_machine", name="Ender 3")[1] == {"removed": False}


def test_machine_key_says_where_never_takes_it(context, tmp_path):
    result, data = call(context, action="machine_key", name="Ender 3")
    assert data["key_present"] is False and "fabrication_ender_3.key" in data["how"]
    assert "CARLEGID_FAB_ENDER_3_KEY" in data["how"] and "Never paste it in the chat" in data["how"]
    key_file = tmp_path / "data" / "secrets" / "fabrication_ender_3.key"
    key_file.parent.mkdir(parents=True)
    key_file.write_text("SECRET\n", encoding="utf-8")
    key_file.chmod(0o600)
    result, data = call(context, action="machine_key", name="Ender 3")
    assert data["key_present"] is True and "SECRET" not in result.output
    missing, _ = call(context, action="machine_key")
    assert not missing.ok and "name the machine" in missing.output


def test_inventory_add_use_and_warnings(context):
    _, spool = call(context, action="add_stock", name="PLA black", material="PLA", grams=1000, price=20)
    assert spool["saved"]["unit"] == "g" and spool["saved"]["kind"] == "filament"
    _, bottle = call(context, action="add_stock", name="Resin grey", material="standard resin", ml=500)
    assert bottle["saved"]["unit"] == "ml" and bottle["saved"]["kind"] == "resin"
    _, used = call(context, action="use_stock", name="PLA black", amount=950)
    assert used["remaining"] == 50 and used["warning"] == "running low"
    _, short = call(context, action="use_stock", name="PLA black", amount=80)
    assert short["remaining"] == 0 and "change the spool" in short["warning"]
    _, fine = call(context, action="use_stock", name="Resin grey", amount=100)
    assert "warning" not in fine and fine["unit"] == "ml"
    assert "the amount used must be positive" in call(context, action="use_stock", name="PLA black")[0].output
    assert "no spool / bottle named 'Nope'" in call(context, action="use_stock", name="Nope", amount=1)[0].output
    assert "needs a name and a material" in call(context, action="add_stock", name="x")[0].output
    assert call(context, action="remove_stock", name="Resin grey")[1] == {"removed": True}
    assert [e["name"] for e in stored(context)["inventory"]] == ["PLA black"]


def test_maintenance_calendar(context):
    _, task = call(context, action="add_task", name="Lubricate rods", every_hours=100, machine_name="Ender 3",
                   hours_now=700)
    assert task["saved"]["machine"] == "Ender 3" and task["saved"]["hours_at_done"] == 700
    call(context, action="add_task", name="Clean bed", every_days=2)
    path = workshop.path_for(context.services.settings.paths.data_dir, "max")
    data = stored(context)
    data["maintenance"][1]["done_at"] -= 3 * 86400                         # done three days ago
    workshop.save(path, data)
    _, due = call(context, action="due", machine_hours={"Ender 3": 812})
    reasons = {item["name"]: item["why"] for item in due["due"]}
    assert "112 h since last done (every 100 h)" in reasons["Lubricate rods"][0]
    assert reasons["Clean bed"] == ["3 days since last done (every 2)"]
    _, done = call(context, action="task_done", name="Lubricate rods", hours_now=812, note="PTFE grease " * 40)
    assert done["hours_at_done"] == 812 and len(done["log"][-1]["note"]) == 300
    _, due = call(context, action="due", machine_hours={"Ender 3": 850})
    assert [item["name"] for item in due["due"]] == ["Clean bed"]
    _, done = call(context, action="task_done", name="Clean bed")
    assert done["log"][-1]["hours"] is None
    assert "no maintenance task named 'X'" in call(context, action="task_done", name="X")[0].output
    assert "give every_hours" in call(context, action="add_task", name="Y")[0].output
    assert call(context, action="remove_task", name="Clean bed")[1] == {"removed": True}


def test_tool_library_and_tool_table(context):
    empty, _ = call(context, action="export_tool_table")
    assert not empty.ok and "the tool library is empty" in empty.output
    call(context, action="add_tool", tool={"number": 2, "diameter_mm": 6, "flutes": 3, "comment": "x" * 200})
    _, tools = call(context, action="add_tool", tool={"number": 1, "diameter_mm": 3.175, "length_offset_mm": 12.5})
    assert [t["number"] for t in tools["tools"]] == [2, 1]
    assert tools["tools"][0]["flutes"] == 3 and len(tools["tools"][0]["comment"]) == 120
    assert tools["tools"][1] == {"number": 1, "diameter_mm": 3.175, "flutes": 2, "type": "end mill",
                                 "material": "carbide", "length_offset_mm": 12.5, "comment": ""}
    _, replaced = call(context, action="add_tool", tool={"number": "2", "diameter_mm": 8})
    assert [(t["number"], t["diameter_mm"]) for t in replaced["tools"]] == [(1, 3.175), (2, 8.0)]
    result, written = call(context, action="export_tool_table")
    table = (context.workspace / "outputs" / "tool.tbl").read_text(encoding="utf-8").splitlines()
    assert written["tools"] == 2 and result.files[0].name == "tool.tbl"
    assert table[0].startswith("T1 P1 D3.1750 Z+12.5000 ;end mill 2F")
    assert table[1].startswith("T2 P2 D8.0000 Z+0.0000")
    _, again = call(context, action="export_tool_table")
    assert again["written"].endswith("tool_2.tbl")                         # never replaces the first
    assert call(context, action="remove_tool", name=2)[1] == {"removed": True}
    assert call(context, action="remove_tool", name="9")[1] == {"removed": False}
    assert [t["number"] for t in stored(context)["tools"]] == [1]
    bad, _ = call(context, action="add_tool", tool={"number": 3})
    assert not bad.ok and "needs number and diameter_mm" in bad.output


def test_remove_tool_on_a_workshop_without_tools(context):
    assert call(context, action="remove_tool", name="1")[1] == {"removed": False}
    assert stored(context)["tools"] == []


def test_unknown_action_and_a_damaged_file(context, tmp_path):
    unknown, _ = call(context, action="fly")
    assert not unknown.ok and "action must be one of list, set_machine" in unknown.output
    path = workshop.path_for(context.services.settings.paths.data_dir, "max")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{not json", encoding="utf-8")
    damaged, _ = call(context)
    assert not damaged.ok and "cannot be read" in damaged.output
