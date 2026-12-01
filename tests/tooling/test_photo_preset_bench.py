"""
The photo preset measurement (scripts/bench/photo_preset_bench.py), offline: no ComfyUI, no GPU.

  - the plan: the reference first, then 20/24/28 steps at 1024x1024, then the sizes at the chosen steps;
  - every graph is CarlEgid's own FLUX 3 graph, seed 42, the reference uploaded as reference.png (no person);
  - ComfyUI's history gives the time, the error and the picture; an out-of-memory error is told apart;
  - the time of one step comes from the step runs; the table keeps every row, a skipped one too.
"""

from __future__ import annotations

from pathlib import Path

from tests.support.script_folders import add_script_folders

add_script_folders("bench")

import photo_preset_bench as pb  # noqa: E402


def test_the_plan_keeps_the_reference_first():
    runs = pb.plan_runs()
    assert [run["name"] for run in runs] == ["reference", "steps20_1024x1024", "steps24_1024x1024",
                                             "steps28_1024x1024", "steps20_1152x1152", "steps20_1280x1280",
                                             "steps20_1024x1280"]
    assert len(runs) <= 8                                              # PHT-1: at most 8 images
    sizes = pb.plan_runs(only="sizes", size_steps=24)
    assert [run["kind"] for run in sizes] == ["reference", "size", "size", "size"]
    assert {run["steps"] for run in sizes[1:]} == {24}
    assert pb.parse_sizes("1152x1152, 1024x1280,896") == ((1152, 1152), (1024, 1280), (896, 896))


def test_the_graphs_are_carlegids_own():
    reference, run = pb.workflow_for(pb.plan_runs()[0], "bench/reference"), pb.plan_runs()[4]
    graph = pb.workflow_for(run, "bench/x")
    assert reference["1"]["class_type"] == "UnetLoaderGGUF" and "20" not in reference
    assert graph["20"] == {"class_type": "LoadImage", "inputs": {"image": "reference.png"}}
    sampler = graph["8"]["inputs"]
    assert (sampler["seed"], sampler["steps"], sampler["cfg"]) == (42, 20, 1.0)
    assert graph["7"]["inputs"]["width"] == 1152 and graph["4"]["inputs"]["text"] == pb.PROMPT
    assert "person" not in pb.REFERENCE_PROMPT.lower() and "woman" not in pb.REFERENCE_PROMPT.lower()


def test_the_history_gives_time_error_and_picture(tmp_path):
    ok = {"status": {"messages": [["execution_start", {"timestamp": 1000}],
                                  ["execution_success", {"timestamp": 62500}]]},
          "outputs": {"10": {"images": [{"filename": "a_00001_.png", "subfolder": "bench"}]}}}
    comfy = pb.Comfy.__new__(pb.Comfy)
    comfy.work = tmp_path
    assert pb.history_seconds(ok) == 61.5 and pb.history_error(ok) == ""
    assert pb.output_file(ok, comfy) == tmp_path / "output" / "bench" / "a_00001_.png"
    oom = {"status": {"messages": [["execution_start", {"timestamp": 0}], ["execution_error", {
        "exception_type": "torch.OutOfMemoryError", "exception_message": "CUDA out of memory. Tried to allocate"}]]}}
    assert pb.is_oom(pb.history_error(oom)) and not pb.is_oom("ValueError: bad size")
    assert pb.offload_of("x\nloaded partially; 3000 MB usable\n") == "partial"
    assert pb.offload_of("loaded completely 6000 5000") == "full" and pb.offload_of("") == ""


def test_step_time_and_table():
    rows = [{"name": "steps20", "kind": "steps", "steps": 20, "width": 1024, "height": 1024, "status": "ok",
             "seconds": 60.0},
            {"name": "steps28", "kind": "steps", "steps": 28, "width": 1024, "height": 1024, "status": "ok",
             "seconds": 80.0},
            {"name": "big", "kind": "size", "steps": 20, "width": 1280, "height": 1280,
             "status": "skipped (time budget)"}]
    assert pb.step_time(rows) == 2.5 and pb.step_time(rows[:1]) is None
    text = pb.table(rows)
    assert text.count("\n") == 4 and "skipped (time budget)" in text and "| 1280x1280 |" in text


def test_the_models_are_found_through_the_extra_paths(tmp_path):
    base = tmp_path / "models_store"
    for folder, name in (("dm", pb.MODEL["unet"]), ("te", pb.MODEL["clip"]), ("v", pb.MODEL["vae"])):
        (base / folder).mkdir(parents=True)
        (base / folder / name).write_bytes(b"")
    root = tmp_path / "ComfyUI"
    root.mkdir()
    assert len(pb.check_models(root)) == 3
    (root / "extra_model_paths.yaml").write_text(
        f"flux3:\n  base_path: {base}\n  diffusion_models: dm\n  text_encoders: te\n  vae: v\n")
    assert pb.check_models(root) == []
    assert Path(pb.__file__).name == "photo_preset_bench.py"


def test_the_dry_run_finds_what_comfyui_would_refuse():
    graph = pb.workflow_for(pb.plan_runs()[1], "bench/x")
    info = {node["class_type"]: {"input": {"required": {}}} for node in graph.values()}
    info["UnetLoaderGGUF"] = {"input": {"required": {"unet_name": [[pb.MODEL["unet"]]]}}}
    info["LoadImage"] = {"input": {"required": {"image": [["other.png"]]}}}
    assert pb.graph_problems(graph, info) == []                       # the reference is uploaded at run time
    info["UnetLoaderGGUF"] = {"input": {"required": {"unet_name": [["something_else.gguf"]]}}}
    del info["ReferenceLatent"]
    problems = pb.graph_problems(graph, info)
    assert any("not offered" in p for p in problems) and any("ReferenceLatent unknown" in p for p in problems)


def test_the_watch_records_the_peaks_interrupts_on_a_chat_and_stops(monkeypatch):
    states = iter([{"used_mb": 3000, "apps": [{"pid": 7, "mb": 2500}, {"pid": 8, "mb": 400}]}] * 2
                  + [{"used_mb": 6100, "apps": [{"pid": 7, "mb": 5600}]}] * 1000)
    monkeypatch.setattr(pb, "gpu_state", lambda: next(states))
    monkeypatch.setattr(pb, "chats_active", lambda: ["c1"])
    calls = []
    watch = pb.Watch(7, lambda: calls.append("interrupt"))
    watch.start()
    for _ in range(100):
        if watch.gpu_peak == 6100:
            break
        watch._halt.wait(0.05)
    watch.stop()                                                       # join() must not trip on Thread internals
    assert not watch.is_alive()
    assert (watch.gpu_peak, watch.comfy_peak, watch.chat, calls) == (6100, 5600, True, ["interrupt"])
