"""
Synthetic triggers of the switch screens (owner 2026-12-11: no switch left "cannot be triggered"): what a short screen
cannot produce by itself is built by the trial, through the app's own paths, on the screen's staging copy only.

  history     a long earlier chat (Probe.history) imported through the OpenAI-compatible endpoint (/v1/chat/completions,
              model "carlegid": the path that imports an external client's history), whose last message is the first
              turn; the run records whether the history really exceeded the window the probe turn reported
              (over_window: the trigger)
  side_steps  after the setup turns, the side-step outcomes the engine itself wrote in the copy's data folder
              (side_steps.json, its own identity keys) are set to FAILS_TO_SKIP useless in a row (primed: the trigger)
  yarn        before the seeded chat, the copy's other llama-server model switched off (its memory freed); after the
              probe, the engine's context decision for the probe's model (GET /api/models/context): yarn = 1 when it
              says "yarn" (the trigger); a GGUF that was not made makes the run missing
  backend     after the turn, which backend served it (GET /api/llamacpp: llamacpp_running, the trigger) and the GPU
              memory in use (nvidia-smi, read only: vram_mb)
  race        a long turn in chat A (the probe's model, on llama-server) and, while it streams, a short question in
              chat B on another model: B's seconds and statuses (the light lane says "while another chat's model is
              busy": the trigger)
  boxes       a frame of known content (screen_samples: a red square at a known place) through the camera route
              (/api/camera/boxes), asked only when the copy's settings and the locate question say so, as the
              interface does (camera_mode.js maybeHighlight): box_hit = a box holds the square's centre
  record      a WAV of two synthetic voices through the record-mode routes (/api/record/start, chunk, stop): speakers;
              a diarization backend that is not installed makes the run missing, with the engine's own reason
Nothing here downloads, installs or touches the live CarlEgid.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import threading
import uuid
from pathlib import Path

FAILS_TO_SKIP = 3                       # engine/agents/strategy/side_steps.py
RECORD_WAIT_S = 240
BOX_CENTRE = (0.75, 0.29)               # screen_samples.boxes_frame: the red square's centre, normalised
# interface/js/components/camera_mode.js LOCATE_PATTERN (the questions that may ask for boxes)
LOCATE = re.compile("|".join((
    r"^\W*which\b", r"\bwhich (one|ones|of|is|are)\b", r"\bwhere (is|are|was|were)\b", r"\bwhere's\b",
    r"\bshow me (where|which)\b", r"\bpoint (to|at|out)\b", r"\bhighlight\b", r"\bcircle\b", r"\bfind (the|my)\b",
    r"\bqual[ei]\b", r"\bdove (è|e'|sono|si trova|si trovano|sta|stanno)", r"\bindica(mi)?\b",
    r"\bmostrami (dove|quale|quali)\b", r"\bevidenzia", r"\bcerchia", r"\btrova (il|la|lo|i|gli|le|l')")), re.I)


def tokens(texts) -> int:
    """About four characters a token (the engine's estimate is of the same order)."""
    return sum(len(text) for text in texts) // 4


# --------------------------------------------------------------------------- #
# Inside a chat run (ChatRunner calls these)
# --------------------------------------------------------------------------- #

def seed_history(runner, history: tuple[tuple[str, str], ...], first: str) -> str:
    """The conversation id of a chat that starts with `history`, its last message `first` answered (one turn)."""
    messages = [{"role": role, "content": text} for role, text in history] + [{"role": "user", "content": first}]
    user = next(message["content"] for message in messages if message["role"] == "user")
    conversation = "vscode" + hashlib.sha256(user.encode()).hexdigest()[:24]      # engine/api/compat/common.py
    runner.client.request("POST", "/v1/chat/completions", {"model": "carlegid", "messages": messages,
                                                          "stream": False}, timeout=600)
    return conversation


def long_history(fact: str, noted: str, tokens_wanted: int) -> tuple[tuple[str, str], ...]:
    """A chat that starts with `fact` and goes on about everyday topics until about `tokens_wanted` tokens."""
    topics = ("le piante grasse", "il pane fatto in casa", "i treni regionali", "le biciclette", "i giochi da tavolo",
              "il caffè", "la raccolta differenziata", "le passeggiate", "i podcast di storia", "la pasta al forno",
              "le stelle cadenti", "l'armadio", "le lampadine", "le gomme dell'auto", "le marmellate", "l'usato")
    found: list[tuple[str, str]] = [("user", fact), ("assistant", noted)]
    number = 0
    while tokens(text for _, text in found) < tokens_wanted:
        topic = topics[number % len(topics)]
        found += [("user", f"Parte {number + 1}: dimmi qualche consiglio pratico su {topic}."),
                  ("assistant", (f"Su {topic}: partire dalle cose semplici, provare un passo alla volta, annotare cosa "
                                 "funziona, chiedere a chi ha più esperienza e tornare sull'argomento dopo qualche "
                                 "giorno per vedere i risultati. ") * 4)]
        number += 1
    return tuple(found)


def free_other_server(runner) -> None:
    try:
        runner.client.request("PUT", "/api/llamacpp/models", {"model": runner.model, "enabled": False})
    except Exception:                                              # noqa: BLE001 - nothing to free then
        pass


def yarn_decided(runner, model: str) -> float:
    try:
        decisions = (runner.client.get("/api/models/context") or {}).get("decisions") or {}
    except Exception:                                              # noqa: BLE001 - no decision read: not reached
        return 0.0
    return float(str((decisions.get(model) or {}).get("limit") or "") == "yarn")


def over_window(history: tuple[tuple[str, str], ...], window: int | None) -> float | None:
    return None if not window else float(tokens(text for _, text in history) > int(window))


def prime_side_steps(data_dir: Path | None) -> float:
    """1 when the engine had written its side-step keys (switch on) and they are now FAILS_TO_SKIP useless."""
    path = (data_dir or Path("/nonexistent")) / "side_steps.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0.0
    if not isinstance(data, dict) or not data:
        return 0.0
    for entry in data.values():
        if isinstance(entry, dict):
            entry["fails"], entry["skipped"] = FAILS_TO_SKIP, 0
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, sort_keys=True), encoding="utf-8")
    os.replace(temporary, path)                                   # atomic, as the engine writes it
    return 1.0


def gpu_used_mb(run=subprocess.run) -> float | None:
    try:
        done = run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"], capture_output=True,
                   text=True, timeout=20)
        return float(done.stdout.split()[0]) if done.returncode == 0 and done.stdout.split() else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def backend_facts(runner, model: str) -> dict:
    try:
        rows = (runner.client.get("/api/llamacpp") or {}).get("models") or []
    except Exception:                                              # noqa: BLE001 - not served by llama-server then
        rows = []
    running = any(row.get("running") for row in rows if str(row.get("name") or row.get("model")) == model)
    return {"llamacpp_running": float(running), "vram_mb": gpu_used_mb(runner.run)}


# --------------------------------------------------------------------------- #
# Runs of their own (no ordinary chat turn)
# --------------------------------------------------------------------------- #

def race(runner, probe, other_model: str) -> dict:
    """Chat A: probe.setup[0] on the copy's model; while it streams, chat B: probe.message on `other_model`."""
    long_chat = str((runner.client.create_conversation(runner.model) or {}).get("id") or "")
    short_chat = str((runner.client.create_conversation(other_model) or {}).get("id") or "")
    first: dict = {}
    worker = threading.Thread(target=lambda: first.update(runner._turn(long_chat, probe.setup[0], {}, [])),
                              daemon=True)
    try:
        worker.start()
        runner.sleep(5)                                             # A is streaming
        found = runner._turn(short_chat, probe.message, {"model": other_model}, [])
        worker.join(timeout=600)
        found["text"] = found.pop("streamed")
        found["long_seconds"] = first.get("seconds")
        found["lane"] = float(any("busy" in status for status in found.get("statuses", [])))
        return found
    finally:
        for chat in (long_chat, short_chat):
            _delete(runner, chat)


def boxes(runner, probe) -> dict:
    sample = runner.samples / probe.upload
    if not sample.is_file():
        return {"missing": f"the sample {probe.upload} was not made (run_all.py --prepare)"}
    chat = str((runner.client.create_conversation(runner.model) or {}).get("id") or "")
    started = runner.clock()
    try:
        wanted = bool((runner.client.get("/api/camera/settings") or {}).get("highlight_boxes"))
        found: dict = {"asked": float(wanted and bool(LOCATE.search(probe.message)))}
        found["boxes"] = (_multipart(runner.client, "/api/camera/boxes", {"conversation_id": chat, "question":
                                     probe.message, "source": "camera"}, "file", sample).get("boxes") or []
                          if found["asked"] else [])
        x, y = BOX_CENTRE
        found["box_hit"] = float(any(box["x"] <= x <= box["x"] + box["w"] and box["y"] <= y <= box["y"] + box["h"]
                                     for box in found["boxes"] if all(k in box for k in "xywh")))
        found["seconds"], found["text"] = round(runner.clock() - started, 2), json.dumps(found["boxes"])[:300]
        return found
    finally:
        _delete(runner, chat)


def record(runner, probe) -> dict:
    sample = runner.samples / probe.upload
    if not sample.is_file():
        return {"missing": f"the sample {probe.upload} was not made (run_all.py --prepare)"}
    chat = str((runner.client.create_conversation(runner.model) or {}).get("id") or "")
    try:
        made = runner.client.post("/api/record/start", {"conversation_id": chat, "consent": True, "language": "it"})
        recording = str(made.get("id") or "")
        _multipart(runner.client, f"/api/record/{recording}/chunk", {"index": "0"}, "audio", sample)
        runner.client.post(f"/api/record/{recording}/stop", {"language": "it"})
        deadline, state = runner.clock() + RECORD_WAIT_S, {}
        while runner.clock() < deadline:
            state = runner.client.get(f"/api/record/{recording}") or {}
            if state.get("state") in ("done", "error"):                # engine/assistant/speech/recording.py
                break
            runner.sleep(5)
        error = str(state.get("speakers_error") or "")
        if error and re.search(r"not installed|unavailable|install", error, re.I):
            return {"missing": f"the record path ran, the speakers could not be told apart: {error[:200]}"}
        speakers = state.get("speakers") or []
        return {"speakers": float(len(speakers) if isinstance(speakers, list) else speakers or 0),
                "text": json.dumps(state.get("notes") or "", ensure_ascii=False)[:300], "error": error[:300]}
    finally:
        _delete(runner, chat)


def _multipart(client, path: str, fields: dict, name: str, file: Path) -> dict:
    boundary = f"carlegid-{uuid.uuid4().hex}"
    kind = {".wav": "audio/wav", ".jpg": "image/jpeg", ".png": "image/png"}.get(file.suffix, "application/octet-stream")
    parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode()
             for key, value in fields.items()]
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="{file.name}"\r\n'
                 f"Content-Type: {kind}\r\n\r\n".encode() + file.read_bytes() + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    with client._open("POST", path, timeout=300, raw=(b"".join(parts), f"multipart/form-data; boundary={boundary}")) \
            as response:
        return json.loads(response.read() or b"{}")


def _delete(runner, chat: str) -> None:
    try:
        runner.client.request("DELETE", f"/api/conversations/{chat}")
    except Exception:                                              # noqa: BLE001 - the copy is thrown away anyway
        pass


OWN_RUNS = {"race": lambda runner, probe: race(runner, probe, runner.other_model), "boxes": boxes,
            "record": record}
