# Camera frame labels, real video length, soundtrack metadata (2026-12-01)

TODO_LIST items F061, F067, F068 (area artifacts / media). What was built, how it was checked, and the numbers.

## F061: which camera frame is "now" (interface.camera_frame_labels, OFF)

**Built.** `engine/storage/camera_frames.py` `frame_labels(history)` gives one line per camera or screen frame of the
history's user messages; `ContextBuilder` (`engine/llm/context/context_builder/builder.py`) writes it right after the
frame's own `[Attached image: ...]` line when the container's labeler is set (`engine/app/container.py`
`_frame_labeler`, which reads `interface.camera_frame_labels` at every build: no restart needed). Frames are attached
in the context builder, not in `engine/agents/chat/streaming.py` (that file only shrinks them after the turn), so the
line is built there.

- The frame of the latest user message: `[Camera frame of now, taken at 14:05:12: this is what the camera shows now;
  the frames in earlier messages are older (the latest of them taken 3 minutes before this one).]`
- Every earlier one: `[Earlier camera frame, taken at 14:02:10, reduced to a thumbnail: not what the camera shows
  now.]` (or "kept at full size" with `camera_keep_frames`). Screen frames say "screen" / "the shared screen".
- A later message without a frame (camera switched off) leaves no frame "of now".
- Prefix cache: an earlier frame's line uses absolute times only, so it never changes once written. The only text that
  changes is the previous message's line going from "of now" to "earlier", at the same turn its image is rewritten as
  a thumbnail anyway (the cache is already broken there). The age ("N minutes before") lives only in the newest line.
- Off (default) = the builder renders exactly as before (test: the off history is byte-identical to a builder with no
  labeler).

**Cost** (CPU, measured): `frame_labels` on a 2000-message history with 100 frames: 1.3 ms per build (3.9 ms with
`strptime`, replaced by slicing); 0.5 ms with no frame. About 27 tokens per frame line.

**A/B** (`scripts/bench/frame_labels_ab.py`, qwen3-vl:8b on Ollama, inside the GPU lock, stopping if a chat starts on
the live CarlEgid): 10 scripted 2-frame scenes (an earlier frame with object A reduced to CarlEgid's 320 px thumbnail,
the frame of now with object B at 1024 px, both re-encoded by `prepare_frame` as camera mode does), the messages built
by CarlEgid's own ContextBuilder with the labels off and on, two questions per scene ("What is in front of the camera
now?", "What changed in front of the camera since before?"), temperature 0, no thinking. Keyword grading: "now" is right
when B's colour and shape are named and A only as what was there before; "changed" is right when both are named, A
before B.

**Not run yet.** The run waited about 50 minutes for the GPU lock, which about 20 other runs were queued on, and it
was withdrawn without touching the GPU. The script and the messages it sends were checked dry (no model): with the
labels off, the two user messages carry only the image lines; with them on, the earlier one says "Earlier camera frame,
taken at 14:01:10, reduced to a thumbnail" and the newest one says "Camera frame of now, taken at 14:02:52 ... taken 1
minute before this one". The grader was checked on hand-written answers. Estimate: 40 calls (10 scenes x 2 questions
x 2 arms) of qwen3-vl:8b with two images each, about 10 minutes plus loading. Command, inside the GPU lock and with no
live chat:

    flock <scratchpad>/gpu.lock timeout 1500 ~/miniforge3/envs/chatbot_llm/bin/python \
        scripts/bench/frame_labels_ab.py --model qwen3-vl:8b --scenes 10 --live-check --out frame_labels_ab.json

Switch it on only if `on_better` > 0 and `on_worse` == 0 (summary printed at the end). Until then the setting stays
off (eval/off_status.yaml: waiting for its A/B).

**Update 2026-12-07: the ages of the earlier frames, the plan.** With live commentary the frames come seconds apart, so
"the latest of them taken a few seconds before" said little. The line of now names the age of each earlier frame, the
latest 4 (`MAX_LISTED_AGES`) newest first, in short exact units (`frame_age`: "8 s", "1 min 20 s", "25 min",
"2 h 5 min"), e.g. `[Camera frame of now, taken at 12:04:31: this is what the camera shows now; the frames in earlier
messages are older, taken 8 s, 20 s and 28 s before this one.]`, and counts the rest ("the latest 4 taken ...,
3 more before them"). The earlier frames' lines are unchanged (no age: they never change, the prefix cache holds);
only the newest line, rewritten at every turn anyway, carries the ages. In the A/B's 2-frame scenes it reads "the
frame in an earlier message is older, taken 1 min 42 s before this one". The lines stay in English with 24 h times,
like every other model-facing note of the history (the reply's language comes from the system prompt's answer
rules). Off, the history is byte-identical to a builder with no labeler (test with camera and screen frames, a
thumbnail, a kept frame and a message without a frame). The A/B is pre-registered in
`eval/plans/f061-frame-labels.yaml` (not run): the script now refuses to run without it, stores its digest and
prints the plan's decision with the exact McNemar p-value for the record.

## F067: the length a generated video reports, interrupted runs

**Before.** `generate_video` told `(frames - 1) / fps` from the frames asked (49 frames -> "2.0 s"); the MP4 was never
probed. A ComfyUI run interrupted in ComfyUI came back as "execution error in ComfyUI" and the exception left the
tool; a conversion stopped half-way (turn stopped) could leave a half-written MP4 in `outputs/`.

**After.**
- `generation.checked_length` probes the converted MP4 (`probe_media`): the length told is the file's own, e.g.
  "Video generated (2.04 s, 49 frames at 24 fps)". A file that differs from the frames asked by more than one frame gets
  a note ("49 frames were asked (2.04 s at 24 fps) but the file lasts 0.50 s: tell the person the real length"). A clip
  that stayed WEBP, or an unreadable file, reports the asked length and says it was not checked.
- `ComfyUIClient._error_message` names an interrupted run ("the run was interrupted in ComfyUI at the node KSampler").
- `GenerateVideoTool` turns any `ComfyUIError` (failed, interrupted, over the time limit, workflow refused) into a clear
  failure: "Video NOT generated: <reason>. No video file was saved; ...".
- `video_editing.ensure_mp4` removes its own half-written MP4 when the conversion is stopped (any exception, including
  a cancelled turn) and re-raises; the WEBP from ComfyUI stays.

**Cost:** one ffprobe per generated clip, 118 ms median (5 runs, 832x480 2 s clip), on a generation of about 135 s.

**Tests** (`tests/unit/tools/media/test_video_length_soundtrack_tags.py`, fake `run_comfy_workflow`, real ffmpeg on
tiny files): the probed length and the one-frame tolerance; WEBP / broken files; the tool's text with a 0.5 s clip for
49 frames asked; an interrupted run gives the failure and leaves `outputs/` empty; ComfyUI's error messages; a
conversion cancelled half-way leaves only the WEBP.

## F068: soundtrack metadata and fit

**Before.** The muxed `<name>_audio.mp4` and the ACE-Step MP3 carried no title / genre / comment (the MP3 kept
whatever ComfyUI wrote), nothing checked the audio stream against the video, and the ComfyUI prefix was
`chatbot_llm/soundtrack`.

**After.**
- `video.soundtrack_metadata`: title from the video's name ("video_00001_" -> "video 00001", the MP3 "... soundtrack"),
  genre from the first soundtrack tag ("instrumental cinematic soundtrack", "ambient soundscape", "soft instrumental
  background music"; "spoken word" for narration alone), comment "generated by CarlEgid / ACE-Step[, narration by
  Piper]; audio: <mode>; mood: <mood>; tags: <tags>".
- The MP4 gets them in the mux command (`build_soundtrack_command(metadata=...)`); the MP3 is rewritten in place by
  `video_editing.tag_audio_file` (stream copy, ComfyUI's own tags dropped with `-map_metadata -1`, a hidden temporary
  removed on failure). A tagging failure only logs: the music is still used.
- After the mux, `stream_durations` (ffprobe, each stream's own duration) and the music's length give notes:
  an audio stream longer than the video, music shorter than the video ("the music lasts 1.0s: the last 2.0s of the
  video have no music"; this replaces the old predicted note for videos over 240 s), or more music cut than the planned
  margin. The planned 1-2 s margin, cut and faded, gives no note.
- Prefix `carlegid/soundtrack`.

**Cost** (median of 5): MP3 tagging 135 ms, the two probes 150-165 ms each; the mux itself unchanged (420-500 ms on
the 2 s clip, run-to-run noise). Against minutes of music generation.

**Tests:** metadata and notes as pure functions; a real soundtrack with a fake ComfyUI: MP4 and MP3 tags read back by
ffprobe, audio stream no longer than the video, prefix, no temporary left; music shorter than the video is told and the
audio is padded, never longer.

**Not checked live:** an MP3 really written by ComfyUI's SaveAudioMP3 and then tagged (ComfyUI was not running and the
GPU was shared). One ACE-Step run of a few seconds on the free GPU would close it: `add_audio_to_video` with
`audio=music` on a short clip, on the staging copy, then `ffprobe -show_entries format_tags` on both files.
