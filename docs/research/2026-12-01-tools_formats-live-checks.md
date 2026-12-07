# Live checks on a staging copy: /v1 endpoints, OpenAPI import, MCP resources (2026-12-01)

TODO_LIST items 18 (UNS-21), 40 (FEAT-5) and 120 (I213 M4). Everything ran on a **staging copy** of CarlEgid
(the staging tool `scripts/dev/staging.py` of the parallel staging work, run from a scratchpad copy: its own copy of the data folder, engine on 8783, port 8785 for a staging ComfyUI),
never on the live instance. The live instance was only asked
`GET /api/chat-active/all` (read only) before each step, so a staging run gives way to a person's chat.

Two phases were planned:

| Phase | Locks | What | State |
|---|---|---|---|
| CPU | staging.lock | `/v1/audio/speech`, `/v1/audio/transcriptions`, the API monitor's SSE, the OpenAPI import of a real service through `carlegid mcp-serve`, the M4 refusals | **done** (06:45-06:48, all 27 checks passed) |
| GPU | gpu.lock, then staging.lock | `/v1/completions` (stream and non-stream), `/v1/embeddings` (bge-m3), `/v1/images/generations` (Z-Image Turbo, 256x256, 4 steps), a staging chat calling the imported connector, a real Qwen3-1.7B LoRA job of a few steps with `resources/list` / `resources/read` on its results | **not run**: see "Left" |

## Method

- Client: plain `httpx` (the official `openai` Python SDK is installed in no environment here; installing it needs
  the owner's OK). MCP: the official MCP SDK client (`mcp` 2.3.0) over stdio, starting the real
  `python -m carlegid_cli mcp-serve` in front of the staging engine.
- Shapes compared by hand with the OpenAI API's OpenAPI specification 2.3.0 (`engine/api/compat/v1_shapes.py`).
- The API monitor was read the way its page reads it: `GET /api/api-monitor/stream` (Server-Sent Events, owner).
- Scripts (scratchpad, not versioned): `c2b32/check.py cpu|gpu OUT.json` (the checks), `c2b32/run_phase.sh`
  (start the copy, one phase, always stop it), `c2b32/run_gpu.sh` (the GPU phase with a staging ComfyUI on 8785),
  `c2b32/notes_service.py` (a small real FastAPI service on 127.0.0.1:18797 with an API key in a header and
  its own generated OpenAPI 3.1 spec), `c2b32/comfy.py` (a staging ComfyUI on 8785 with its own folders).

## Results (CPU phase)

### UNS-21: audio endpoints and the API monitor

| Request | Answer | Time |
|---|---|---|
| `POST /v1/audio/speech` wav, voice `alloy` (read by the default Piper voice) | 200 `audio/wav`, RIFF, 3.42 s of audio, 151 KB, `X-Voice: default` | 14.3 s (first call, see the fix below) |
| `POST /v1/audio/speech` default format | 200 `audio/mpeg`, 13.4 KB | 1.06 s |
| `POST /v1/audio/speech` `speed: 9` | 400 `{"error": {"message", "type": "invalid_request_error", "param": "speed", "code": null}}` | 22 ms |
| `POST /v1/audio/transcriptions` json (the speech above fed back) | 200 `{"text"}` only | 81.7 s (CPU, first load of faster-whisper small, under a load average near 60) |
| `... verbose_json` + `timestamp_granularities[]=word` | 200 `task, language, duration, text, segments, words[{word, start, end}]`, 11 words, duration 2.94 s | 39.2 s |
| `... srt` | 200, `1\n00:00:00,000 --> 00:00:03,240\n...` | 25.6 s |

The English text read by an Italian voice was transcribed as Italian-accented English ("Testaging Copic Access
Beach..."): the shapes are right; the words are the voice's, not the endpoint's.

API monitor (SSE): the stream opened for the owner, sent 6 snapshot events during the phase, and listed all six
requests with endpoint, client (`c2b32-staging-check/1`), caller `local`, model, status, total time, tokens
(speech: prompt tokens of the text; transcription: completion tokens of the text heard) and the 400's error line
("speed must be between 0.25 and 4.0"); its window: speech 3 requests / 1 error, p50 1058 ms, p95 14290 ms;
transcriptions 3 / 0, p50 39154 ms, p95 81735 ms. No record carried a prompt or an answer text. TTFT is empty for
these endpoints by design (no stream).

**Fixed from this check** (commit dca279f2c): the first `/v1/audio/speech` listed the voices on the event loop,
and that listing runs `python -c 'import kokoro'` in the voice environment (15-20 s under load): the whole engine
stalled during the first call; the first transcription imported faster-whisper there too. Both run in a thread
now (test in `tests/unit/api/compat/test_v1_endpoints.py`). The GPU phase re-measures it (`speech_probe`: the
engine's `/api/health` polled every 0.2 s during the first speech call, max must stay under 2 s).

### FEAT-5: OpenAPI import of a real service

| Step | Result |
|---|---|
| Import by address of the staging engine's own `/openapi.json` | refused, 400 "the address points to CarlEgid itself" (the SSRF guard's rule: CarlEgid's own ports) |
| The same spec pasted as text (708 KB) | parsed: 493 operations, 7 skipped ("its body is multipart/form-data, not JSON"), 282 writes, 0 descriptions replaced, 48 ms for the whole request |
| Preview of the real service by address | 15 ms; title "Lab notes", base URL from `servers`, auth = API key in the header `X-API-Key`, 4 operations (3 reads, 1 write) |
| Import of `list_notes`, `read_note`, `note_stats` | connector `api_labnotes`, group "imported", off, address saved, `needs_secret`; 79 ms |
| `data/openapi_connectors.json` | in the staging data folder, mode 600 |
| Secret saved, connector on (writes off by default) | row `secret: file`, `enabled: true`, `writes: false` |
| `carlegid mcp-serve` (official MCP SDK client) | lists `connector_api_labnotes` |
| Read `note_stats` | the service answered `{count: 2}` with the saved key; a dialog was asked (reads ask by default) |
| Read `read_note {note_id: 2}` | the path value filled, the note back, wrapped as untrusted external content |
| Write `add_note` with writes off | refused before any request: the operation is not even offered; nothing reached the service |
| Writes on + trusted reads; `add_note` declined | asked ("CHANGES with add_note ..."), refused, nothing written |
| `add_note` allowed once | asked again, one `POST /notes` with the key |
| Trusted reads: `list_notes` | no dialog, the new note listed |
| Remove | route `{"removed": true}`, record gone, tool gone, its secret file removed |

What reached the service (its own request log): 4 x `GET /openapi.json` (previews and import, no key, as
designed), then only `GET /stats`, `GET /notes/2`, one `POST /notes` (the allowed write), `GET /notes?limit=5`,
each with the right key. Nothing else.

### I213 M4: resources through a real MCP client (refusals only)

`initialize` answered protocol 2025-11-25 with the `resources` capability; `resources/list` answered (no run in
the copy yet: empty); `resources/read` of a file of the data folder that is not a run result: **-32602**;
`resources/templates/list`: empty.

## Left

1. **GPU phase not run** (needs_long_run, about 25-35 minutes inside the locks). On 2026-12-01 afternoon two other
   jobs held `staging.lock` and `gpu.lock` in opposite order and every waiter was stuck; the coordinator asked the
   owner to break it. Lock order from now on: **gpu.lock first, then staging.lock**. The exact command (the staging
   copy `staging_c2b32` is already prepared: artifacts origin off, ComfyUI on 8785 with `autostart: false`,
   `free_llm_vram_before: false` because the image is the first GPU call, image steps 4):

   ```bash
   S=/home/user/.claude_tmp/claude-1000/-home-user-PYTHON-CODE-CarlEgid-MCB/36088901-bacb-4f29-860c-cd1a41101e65/scratchpad
   flock -w 7200 $S/gpu.lock flock -w 7200 $S/staging.lock bash $S/c2b32/run_gpu.sh > $S/c2b32/run_gpu.log 2>&1
   ```

   It writes `$S/c2b32/result_gpu.json`; `C2B32_ONLY=v1` (or `m4`, `chat`) limits it to one part. It yields when a
   chat starts on the live CarlEgid (asks the LoRA job to stop with a checkpoint). Expected outputs: the
   completion shapes (`text_completion`, `choices[{text, index, logprobs, finish_reason}]`, `usage`), the stream
   ending with `data: [DONE]` and its TTFT in the monitor, embeddings 2 x 1024 float and the same vector in base64,
   a 256x256 PNG with `revised_prompt`; for M4, the ended run's `resource_link` items with `mimeType` and `size`,
   `resources/read` of `plan.json` and `metrics/run_metrics.json` as JSON text, the adapter folder as a JSON text
   listing (never a blob), its `.safetensors` never sent as bytes, the base model's `config.json` -32602.
2. **Official `openai` SDK**: blocked, needs `pip install openai` with the owner's OK.
3. **Loss chart PNG and comparison report**: nothing in `scripts/training` or `mlresearch` writes
   `metrics/loss.png` or `comparison.json|.md` yet, so those two resource links never appear: E1 / E4, not M4.

## Owner steps (for the guided page)

- [ ] More > **API monitor**: open it once in the real browser while a client calls `/v1` (for example Continue or
      `curl http://127.0.0.1:8780/v1/models`): the request appears within a second with its client, status and
      time; a streamed chat shows its time to the first token.
- [ ] Optional: Settings > Native connectors > **Import from OpenAPI…** with a service of your own (the address of
      its `openapi.json`), choose a few read operations, switch it on, ask the chat to use it, then remove it.
