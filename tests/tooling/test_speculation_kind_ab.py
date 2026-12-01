"""
The speculation-per-turn-kind A/B (scripts/bench/speculation_kind_ab.py, speculation_kind_prompts.py) without a
model, a GPU or a server: the prompts, the interleaved schedule, the duration estimate (under the 2 h ceiling), the
server command of each arm, the summary and the decision rule, and a dry run that starts nothing.
"""

from __future__ import annotations

import pytest

from tests.support.script_folders import add_script_folders

add_script_folders("bench")

import speculation_kind_ab as ab  # noqa: E402
import speculation_kind_prompts as kit  # noqa: E402


def test_twelve_fixed_prompts_three_per_kind_interleaved():
    prompts = kit.prompts()
    assert [p.kind for p in prompts] == list(kit.KINDS) * 3
    assert prompts == kit.prompts()                                         # deterministic
    edit = next(p for p in prompts if p.kind == kit.EDIT)
    assert "def check_weight" in edit.text and edit.tokens() > 800         # a whole file to copy back
    typos = next(p for p in prompts if p.name == "typos")
    assert "allmost" in typos.text and "allmost" not in kit.PASSAGE
    tools = [p for p in prompts if p.kind == kit.TOOL]
    assert len(tools) == 3 and {t["function"]["name"] for t in kit.TOOLS} == {"read_file", "run_command",
                                                                              "search_code"}


def test_the_schedule_interleaves_both_arms_in_every_repetition():
    blocks = ab.schedule(3)
    assert len(blocks) == 6
    for repetition in (1, 2, 3):
        assert sorted(b["arm"] for b in blocks if b["repetition"] == repetition) == sorted(ab.DEFAULT_ARMS)
    assert len({tuple(b["arm"] for b in blocks if b["repetition"] == r) for r in (1, 2, 3)}) == 2   # both orders


def test_three_arms_each_once_per_repetition_in_varied_orders():
    arms = ("none", "ngram-mod", "mtp")
    blocks = ab.schedule(4, arms)
    assert len(blocks) == 12
    orders = [tuple(b["arm"] for b in blocks if b["repetition"] == r) for r in (1, 2, 3, 4)]
    assert all(sorted(order) == sorted(arms) for order in orders) and len(set(orders)) > 1
    assert ab.schedule(3) == ab.schedule(3, ab.DEFAULT_ARMS)                        # two arms: as before


def test_the_estimate_is_honest_and_under_the_ceiling():
    found = ab.estimate(3)
    assert found["blocks"] == 6 and found["low_min"] < found["total_min"] < found["high_min"] < 120
    one = ab.block_seconds(kit.prompts())
    assert one == pytest.approx(found["block_s"], abs=1)
    assert ab.estimate(3, gen_tps=7.5)["total_min"] > ab.estimate(3)["total_min"]       # a slower model: longer


def test_each_arm_differs_only_by_its_speculation():
    none = ab.server_command("llama-server", "/m.gguf", 8080, 16384, ["-ngl", "999"], "none")
    ngram = ab.server_command("llama-server", "/m.gguf", 8080, 16384, ["-ngl", "999"], "ngram-mod")
    assert "--spec-type" not in none and ngram == none + ["--spec-type", "ngram-mod"]
    mtp = ab.server_command("llama-server", "/m.gguf", 8080, 16384, ["-ngl", "999"], "mtp")
    assert mtp == none + ["--spec-type", "draft-mtp"]


def test_arms_are_checked_on_the_command_line():
    assert ab.parse(["run", "--gguf", "/m.gguf"]).arms == ab.DEFAULT_ARMS
    assert ab.parse(["run", "--gguf", "/m.gguf", "--arms", "none, mtp,ngram-mod"]).arms == ("none", "mtp", "ngram-mod")
    for wrong in ("ngram-mod,mtp", "none", "none,eagle"):
        with pytest.raises(SystemExit):
            ab.parse(["run", "--gguf", "/m.gguf", "--arms", wrong])


def rows(ratios: dict[str, float]) -> list[dict]:
    out = []
    for kind, ratio in ratios.items():
        for tps in (10.0, 11.0, 12.0):
            out.append({"kind": kind, "arm": "none", "tokens_per_s": tps, "draft_n": 0, "draft_n_accepted": 0})
            out.append({"kind": kind, "arm": "ngram-mod", "tokens_per_s": tps * ratio, "draft_n": 100,
                        "draft_n_accepted": 50})
    return out


def test_the_decision_needs_gains_on_edit_and_quote_and_none_on_chat():
    cells = ab.summarise(rows({"edit": 1.5, "quote": 1.2, "chat": 0.95}))
    assert cells["edit"]["ratio"] == 1.5 and cells["edit"]["ngram-mod"]["acceptance"] == 0.5
    assert cells["edit"]["none"]["acceptance"] is None and cells["edit"]["none"]["median_tps"] == 11.0
    assert ab.decision(cells)[0]
    assert not ab.decision(ab.summarise(rows({"edit": 1.5, "quote": 1.05, "chat": 0.95})))[0]
    assert not ab.decision(ab.summarise(rows({"edit": 1.5, "quote": 1.2, "chat": 1.1})))[0]
    assert not ab.decision(ab.summarise(rows({"edit": 1.5, "chat": 0.9})))[0]          # quote not measured
    assert cells["edit"]["mtp_ratio"] is None and ab.mtp_view(cells) == []


def test_the_mtp_arm_is_reported_beside_the_decision():
    found = rows({"edit": 1.5, "quote": 1.2, "chat": 0.95})
    found += [{"kind": kind, "arm": "mtp", "tokens_per_s": 11.0 * ratio, "draft_n": 10, "draft_n_accepted": 7,
               "wall_s": 1.0} for kind, ratio in (("tool", 1.3), ("chat", 0.8)) for _ in range(3)]
    found += [{"kind": "tool", "arm": "none", "tokens_per_s": 11.0, "wall_s": 1.4} for _ in range(3)]
    cells = ab.summarise(found)
    assert cells["tool"]["mtp_ratio"] == 1.3 and cells["chat"]["mtp_ratio"] == 0.8
    assert ab.decision(cells)[0]                                                      # mtp never decides
    lines = ab.mtp_view(cells)
    assert any(line.startswith("tool: mtp/none 1.3") and "pays" in line and "1.0 s against 1.4 s" in line
               for line in lines)
    assert any(line.startswith("chat:") and "costs" in line for line in lines)


def test_a_dry_run_prints_the_plan_and_starts_nothing(monkeypatch, capsys):
    import speculation_kind_live as live

    monkeypatch.setattr(live, "run_live", lambda *a: pytest.fail("a dry run started the A/B"))
    assert ab.main(["run", "--gguf", "/m.gguf", "--binary", "/bin/llama-server", "--dry-run"]) == 0
    text = capsys.readouterr().out
    assert "Estimated duration: about" in text and "--spec-type ngram-mod" in text and "nothing started" in text
    assert "draft-mtp" not in text
    assert ab.main(["run", "--gguf", "/m.gguf", "--binary", "/b", "--arms", "none,ngram-mod,mtp", "--dry-run"]) == 0
    assert "--spec-type draft-mtp" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        ab.parse(["run", "--gguf", "/m.gguf", "--cap-minutes", "200"])          # above the owner's 2 h ceiling


def test_only_what_holds_the_gpu_blocks_the_start(tmp_path):
    import speculation_kind_live as live

    def process(pid, comm, program):
        folder = tmp_path / str(pid)
        folder.mkdir()
        (folder / "comm").write_text(comm + "\n")
        (folder / "cmdline").write_bytes(program.encode() + b"\0-m\0model.gguf\0")

    process(11, "llama-server", "/home/u/.local/opt/llama.cpp-b1/llama-server")        # CarlEgid's: refuses
    process(12, "llama-server", "/snap/ollama/144/lib/ollama/llama-server")             # Ollama's runner: ollama_loaded
    process(13, "python", "/usr/bin/python")
    (tmp_path / "self").mkdir()
    assert live.other_servers(tmp_path) == [11]

    class Client:
        def get(self, url, timeout):
            models = [{"name": "bge-m3:latest", "size_vram": 0}, {"name": "qwen3.5:4b", "size_vram": 3436466666},
                      {"name": "old-ollama"}]                                               # no size_vram: counted
            return type("Answer", (), {"json": lambda self: {"models": models}})()

    assert live.ollama_loaded(Client()) == ["qwen3.5:4b", "old-ollama"]
