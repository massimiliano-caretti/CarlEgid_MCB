# T20: video extend, soundtrack and crash resume on 8 GB; TeX fonts on the first compile (2026-12-01)

TODO item T20 has two halves.

## The TeX half: done

`tests/unit/tools/files/test_fl_latex_sandbox.py::test_a_normal_document_with_fonts_still_compiles_in_the_sandbox`
runs a real first lualatex + fontspec compile in the bubblewrap TeX sandbox with a fresh luaotfload cache. It passed
again here on 2026-12-01: the whole file, 8 passed in 16 s, none skipped.

## The ComfyUI half: prepared, not run (long run)

The live check needs real Wan2.2-TI2V-5B segments on the 8 GB GPU: about 35 minutes, more than the 30 minutes one
agent may use. It is ready as one command for the GPU queue (below). Before writing it, a read of the code showed that
the planned crash test would have failed for two reasons. Both are fixed and covered by tests.

### Two defects the crash test would have hit

1. **A ComfyUI killed during a segment made the generation wait 30 minutes.** `ComfyUIClient.wait_for_outputs`
   treated every transport error on `GET /history` as "ComfyUI is busy" and polled until
   `comfyui.generation_timeout_s` (1800 s). A refused connection means nothing listens any more: the process is gone and
   its prompt with it (a restarted ComfyUI forgets its queue). Now:
   - when the ComfyUI that CarlEgid started has exited (`ComfyUIServerManager.ended_here()`, passed by
     `generation.py`), the first refused connection fails the wait with "ComfyUI stopped during the generation";
   - a ComfyUI that someone else started fails after `SERVER_GONE_S` (60 s) of refused connections;
   - slow answers and a short refusal followed by an answer still wait, as before.
   Measured with the real server manager and a fake ComfyUI killed with SIGKILL: the wait fails on the next poll
   (1.5 s; the whole test, the fake ComfyUI's start included, takes 3.8 s), not after 1800 s.
2. **A failed extension lost its finished steps.** Only an engine crash or shutdown left a video job in the journal.
   When the job itself failed (ComfyUI killed, out of memory in step 2 of 2), `finish_job` deleted it: the step 1 file
   stayed on disk but was not in the chat and could not be resumed, so the user started again from step 1. Now
   `TurnJournal.fail_job` keeps a failed job that has finished steps and a recorded request as interrupted (reason
   `failed`, the error kept). The chat's resume card offers "Resume the video extension (1 of 2 done)" and shows the
   error as the cause, with the existing string "Video processing failed: {error}". A job that failed before any step
   is removed as before.

Files: `engine/integrations/comfyui/comfyui_client.py`, `engine/integrations/comfyui/server_manager.py`,
`engine/tools/media/generation.py`, `engine/agents/runs/turn_journal.py`, `engine/api/routes/files/videos.py`,
`interface/js/components/resume_card.js`. Tests: `tests/unit/integrations/comfyui/test_comfyui_gone.py` (3, one with a
real child process), `tests/unit/agents/runs/test_video_job_resume.py` (2 new). No new UI string and no new setting.

### The long run

`scripts/bench/video_crash_resume_run.py` runs everything on a staging copy:

- engine on 8783, interface port 8784 (not started), its own ComfyUI on 8785; a fresh data folder in the stage;
- the staging ComfyUI starts from the shared install (`~/ComfyUI`, the `comfyui` environment). Every folder it writes
  (`--output/--temp/--input/--user-directory`, database in memory) points into the stage, and
  `PYTHONDONTWRITEBYTECODE=1`, so the shared install stays read only. Only the staging ComfyUI is ever killed: its PID
  is read from the staging data folder and checked to be a `main.py` with `--port 8785`;
- no llama-server of its own, channels and the avatar off, no API key: the /v1 routes accept the local caller;
- music: `acestep_v1.5_turbo.safetensors`, the ACE-Step model installed here. The versioned default
  `ace_step_v1_3.5b.safetensors` is not installed on this computer;
- lowest size used: 512x288 (16:9, multiples of 32), the configured 20 steps, extensions of 49 frames (2 s).

The minimal case set, in one job:

| Step | What | Checked |
|---|---|---|
| 1 | `POST /v1/videos {prompt, seconds: "3"}` | one segment of 73 frames; ffprobe duration |
| 2 | `POST /api/videos/extend {2 prompts, audio: music}` | step 1 done (`<clip>_ext1.mp4`, sha256 kept) |
| 3 | SIGKILL of the staging ComfyUI during step 2's sampling (`--crash engine`: SIGKILL of the staging engine, then a restart that reaps its orphan ComfyUI) | the job fails at once; `GET /api/chat/{id}/interrupted`: resumable, 1 of 2 done |
| 4 | `POST /api/videos/jobs/{id}/resume` | the result is exactly ext1 + ext2 + ext2_audio (no ext3, so step 1 was not made again); ext1 unchanged; durations ≈ 3.04 / 5.04 / 7.04 s (±0.25); AAC stream in the _audio file |

Expected time: 2 ComfyUI starts (~1 min each), 3 full segments plus one partial (about 3-5 min each at 512x288 on
the RTX 3070 Laptop, model loads included), and 10 s of ACE-Step 1.5 turbo music. **About 35 minutes**; the budget
is 45 (`--budget-min`, exit 4 when passed).

Command (inside the GPU queue; the script takes both locks itself):

```
~/miniforge3/envs/chatbot_llm/bin/python scripts/bench/video_crash_resume_run.py \
    --stage <scratchpad>/staging_t20 --staging-lock <scratchpad>/staging.lock --gpu-lock <scratchpad>/gpu.lock \
    --lock-wait-s 3600 --release-idle
```

Safety: nothing starts while a chat is active on the live CarlEgid (`/api/chat-active/all`), while the staging ports
are taken, or while less than 7000 MB of VRAM is free. `--release-idle` first asks the live CarlEgid to free its
**idle** models (`POST /api/system/release`, as `lora_backend_bench.py --release`). A watcher checks for live chats
every 5 s. When one starts, the script kills the staging ComfyUI, stops staging and exits 3. Whatever happens, the
staging engine is stopped, a leftover staging ComfyUI is killed, ports 8783-8785 are checked free and the staging data
folder is removed (`--keep-data` keeps it), all before the staging and GPU locks are released. Exit 0 = passed,
1 = failed (the report says how far it got), 2 = not started, 3 = yielded to a live chat, 4 = over the budget.
The report is `<stage>/report.json`.

Note: the staging engine uses the shared Ollama, like any staging engine. With `comfyui.free_llm_vram_before`
it unloads Ollama's models before each segment. Once the GPU lock is held and no chat is active, that only costs
the live CarlEgid a reload.

### Dry run (no GPU)

`--dry-run` takes the staging lock and runs the checks: no live chat, ports free, ffmpeg, the six model files
present. It writes the staging settings, starts the staging engine, calls `/v1/videos`, creates a chat with an upload,
then stops. The shared staging lock was held by a queue of other runs for more than 10 minutes. The command waited
10 minutes, then refused cleanly (exit 2, nothing started). That refusal path is now proven. The same code then ran
on free scratch ports with a private lock: the engine started in 11.2 s and 12.2 s, `/v1/videos` answered an empty
list, the upload was registered, no ComfyUI was started, and the clean stop took 0.3-0.4 s with the ports free. The
model files were all found (Wan2.2-TI2V-5B Q8 GGUF, umt5 fp8, wan2.2 VAE, ACE-Step 1.5 turbo + its text encoder +
VAE). Free VRAM at that moment: 2798 MB (other runs on the GPU), so a real run would have refused to start.
`tests/tooling/test_video_crash_resume_run.py` covers the staging settings, the refusals and the verdict.
