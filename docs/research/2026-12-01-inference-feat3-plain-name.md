# FEAT-3: a folder chatted with as it is, under its plain name (2026-12-01)

## The naming (done)
A model of the steering backend with no direction file is the folder itself (a fine-tuning run's adapter or full
model, any Hugging Face folder): it was still listed as `<name>:steered`. Now
`engine/llm/activation_steering/backend/models.py` names it by `model_name(name, direction)`:
- with a direction: `<name>:steered`, as before;
- without: the plain name (`plain_name` drops a `:steered` the owner typed).

No collision with another source: Ollama lists every model with its tag (`qwen3:latest`), and the save route
(`PUT /api/steering/models`, `free_plain_name`) gives a plain name another source already lists, as `<name>` or
`<name>:latest`, the next free `<name>-hf`, `<name>-hf2`... So a chat that names an Ollama or llama.cpp model is
never routed to the folder.

Migration (automatic, nothing rewritten on disk): an entry stored before (`steering_models.json`, `"name":
"run-7:steered"` with no direction) is listed as `run-7` at the next start, and the old name still reaches it
(`get`, `handles`, the live scale, `delete_model`, the lab): a conversation or a setting that names `run-7:steered`
keeps working. The file stays readable by the previous version (it still holds the old name until the entry is
saved again; the previous version adds `:steered` to whatever name it reads).

Tests: `tests/unit/llm/activation_steering/test_steering.py` (`test_plain_model_listed_without_the_steered_suffix`,
`test_plain_name_never_taken_from_another_source`, and the save / delete test now expecting the plain name); the
whole steering suite passes (33 passed, 17 skipped: the torch-side checks need torch in the engine's Python).

## The real run's adapter in a real chat (not run in this wave)
Prepared, not run: the GPU lock had about twenty jobs queued (each up to 45 minutes) and the staging lock four. The
check needs both, about 10 minutes of GPU:

1. A staging copy (its own copied data, ports 8783-8785) with the optional backends on (the steering backend is in
   the `backends` feature, which the staging tool turns off) and no llama.cpp model, `steering.python` the training
   Python (it has peft).
2. `POST /api/training/start` with Qwen3-1.7B, a 24-row dataset that teaches one fixed answer, rank 8, 2 epochs,
   `max_seq` 128, `learning_rate` 1e-3, `gradient_accumulation` 1 (a few dozen steps), confirmed; wait for
   `finished` in `/api/training/state`.
3. `GET /api/model-hub/finetuned`, then "Chat with it" through the API: `PUT /api/steering/models` with the run's
   handle and adapter path. Expected: the saved name is the handle, without `:steered`, listed in `/api/models` with
   source `steered`.
4. One `/api/chat` turn with that model ("What is the secret word?"); the answer should be the trained one, from the
   worker's merged adapter; the old name `<handle>:steered` should still answer `/api/steering/scale`.
The script that does all of it (it yields when a live chat is active and stops only the engine it started) is in
the session's scratchpad (`staging_wf23/feat3_check.py`, with `make_feat3_config.py` for the configuration).
