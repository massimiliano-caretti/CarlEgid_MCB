"""
A/B of the camera frame labels (interface.camera_frame_labels, TODO_LIST F061): does one line per frame ("frame of
now, taken at ..." / "earlier frame, reduced to a thumbnail") help a vision model tell what the camera shows NOW from
what it showed before?

Scripted 2-frame sequences: in each scene an earlier frame (object A, reduced to CarlEgid's thumbnail) and the frame of
now (object B, at the camera's frame size), rendered into the model's messages by CarlEgid's own ContextBuilder with
the labels off (arm "off") and on (arm "on"); two questions per scene ("what is there now", "what changed"). Graded by
keywords (colour and shape of A and B), every answer saved for reading.

    python scripts/bench/frame_labels_ab.py --model qwen3-vl:8b --scenes 10 --out <file.json>

Pre-registered plan: eval/plans/f061-frame-labels.yaml (the run refuses to start without it; the result stores its
digest and the plan's decision: ON only with on_better >= 1 and on_worse == 0).

Uses Ollama at 127.0.0.1:11434 as CarlEgid does (an installed model, nothing downloaded); run it inside the GPU lock
and never while someone chats on the live CarlEgid (it stops when a chat starts: --live-check).
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import math
import re
import ssl
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from PIL import Image, ImageDraw  # noqa: E402

from engine.llm.context.context_builder import ContextBuilder  # noqa: E402
from engine.maintenance.evaluation.plans import digest, load  # noqa: E402
from engine.storage.camera_frames import (CAMERA_ORIGIN, THUMBNAIL_QUALITY, _encode_jpeg,  # noqa: E402
                                          frame_labels, prepare_frame)

PLAN = "f061-frame-labels"                  # eval/plans/f061-frame-labels.yaml, written before the run
OLLAMA = "http://127.0.0.1:11434"
LIVE = ("https://127.0.0.1:8780", "http://127.0.0.1:8780")
COLOURS = {"red": (220, 30, 30), "blue": (30, 70, 220), "green": (30, 160, 60), "yellow": (240, 210, 20),
           "purple": (130, 40, 170), "orange": (245, 130, 20)}
SHAPES = ("circle", "square", "triangle")
SCENES = [(("red", "circle"), ("blue", "square")), (("green", "triangle"), ("yellow", "circle")),
          (("purple", "square"), ("orange", "triangle")), (("blue", "circle"), ("red", "triangle")),
          (("yellow", "square"), ("green", "circle")), (("orange", "circle"), ("purple", "triangle")),
          (("red", "square"), ("green", "triangle")), (("blue", "triangle"), ("yellow", "square")),
          (("green", "square"), ("red", "circle")), (("purple", "circle"), ("blue", "triangle"))]
QUESTIONS = {"now": "What is in front of the camera now? Answer in one sentence.",
             "changed": "What changed in front of the camera since before? Answer in one sentence."}
SYSTEM = ("You are CarlEgid, a local assistant. The user has the camera on: each of their messages may carry the "
          "camera frame taken when it was sent. Answer briefly.")
CHANGE_WORDS = re.compile(r"\b(before|earlier|previous|previously|no longer|replaced|gone|instead|now|changed|"
                          r"was|were|from)\b", re.I)


def draw_frame(colour: str, shape: str, size=(1280, 960)) -> bytes:
    """A plain desk-like frame with one big coloured shape (PNG bytes, re-encoded below as CarlEgid does)."""
    image = Image.new("RGB", size, (235, 232, 225))
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, int(size[1] * 0.7), size[0], size[1]), fill=(150, 120, 90))           # the table
    cx, cy, r = size[0] // 2, int(size[1] * 0.45), size[1] // 5
    fill = COLOURS[colour]
    if shape == "circle":
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=fill)
    elif shape == "square":
        draw.rectangle((cx - r, cy - r, cx + r, cy + r), fill=fill)
    else:
        draw.polygon([(cx, cy - r), (cx - r, cy + r), (cx + r, cy + r)], fill=fill)
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


def write_frames(folder: Path, index: int, earlier: tuple[str, str], now: tuple[str, str]) -> tuple[dict, dict]:
    """The two attachments exactly as camera mode stores them: the earlier one already reduced to a thumbnail."""
    names = (f"camera_20261201_14{index:02d}10.jpg", f"camera_20261201_14{index + 1:02d}52.jpg")   # as the messages
    first, second = folder / f"{index}_{names[0]}", folder / f"{index}_{names[1]}"
    with Image.open(io.BytesIO(prepare_frame(draw_frame(*earlier), 1024))) as image:
        first.write_bytes(_encode_jpeg(image, 320, THUMBNAIL_QUALITY))
    second.write_bytes(prepare_frame(draw_frame(*now), 1024))
    make = lambda n, name, path: {"id": f"{index}-{n}", "kind": "image", "name": name, "origin": CAMERA_ORIGIN,  # noqa: E731
                                  "path": str(path)}
    return make(1, names[0], first), make(2, names[1], second)


def history(index: int, earlier_att: dict, now_att: dict, earlier: tuple[str, str], question: str) -> list[dict]:
    return [
        {"seq": 1, "role": "user", "content": "Look at this.", "attachments": [earlier_att],
         "created_at": f"2026-12-01T13:{index:02d}:10+00:00"},
        {"seq": 2, "role": "assistant", "content": f"I see a {earlier[0]} {earlier[1]} on the table.",
         "created_at": f"2026-12-01T13:{index:02d}:15+00:00"},
        {"seq": 3, "role": "user", "content": question, "attachments": [now_att],
         "created_at": f"2026-12-01T13:{index + 1:02d}:52+00:00"},
    ]


async def messages(stored: list[dict], labels: bool) -> list[dict]:
    builder = ContextBuilder(16384)
    builder.frame_labeler = frame_labels if labels else None
    model = SimpleNamespace(name="vision", has_vision=True, has_tools=False, context_length=16384, whole_cache=False)
    split = await builder.convert_and_split(stored, model, 12000, state_key=f"ab-{labels}")
    return [{"role": "system", "content": SYSTEM}, *split.kept]


def ask(model: str, msgs: list[dict]) -> tuple[str, float]:
    body = json.dumps({"model": model, "messages": msgs, "stream": False, "think": False, "keep_alive": "10m",
                       "options": {"temperature": 0, "num_predict": 120, "num_ctx": 8192}}).encode()
    request = urllib.request.Request(f"{OLLAMA}/api/chat", data=body, headers={"Content-Type": "application/json"})
    started = time.monotonic()
    with urllib.request.urlopen(request, timeout=600) as response:
        answer = json.loads(response.read().decode())
    return answer["message"]["content"].strip(), time.monotonic() - started


def live_chats() -> list:
    """The live CarlEgid's chats in progress ([] when it does not run)."""
    context = ssl._create_unverified_context()
    for base in LIVE:
        try:
            with urllib.request.urlopen(base + "/api/chat-active/all", timeout=10, context=context) as response:
                return list(json.loads(response.read().decode()).get("conversation_ids") or [])
        except Exception:
            continue
    return []


def grade(kind: str, answer: str, earlier: tuple[str, str], now: tuple[str, str]) -> bool:
    text = answer.lower()
    has_now = now[0] in text and now[1] in text
    has_earlier = earlier[0] in text
    if kind == "now":                    # B named; A only as what was there before
        return has_now and (not has_earlier or bool(CHANGE_WORDS.search(text)))
    # changed: both named, A before B in the sentence ("the red circle was replaced by a blue square")
    return has_now and has_earlier and text.find(earlier[0]) < text.find(now[0])


def mcnemar_p(better: int, worse: int) -> float:
    """Exact two-sided McNemar p-value on the discordant units (1.0 with none)."""
    n = better + worse
    if n == 0:
        return 1.0
    return min(1.0, 2 * sum(math.comb(n, k) for k in range(min(better, worse) + 1)) / 2 ** n)


def decide(plan: dict, better: int, worse: int) -> dict:
    """The plan's pre-set rule (eval/plans/f061-frame-labels.yaml frozen.decision), with McNemar's p for the record."""
    limits = plan["thresholds"]
    failed = [clause for clause, ok in (("on_better >= %d" % limits["min_on_better"], better >= limits["min_on_better"]),
                                        ("on_worse <= %d" % limits["max_on_worse"], worse <= limits["max_on_worse"]))
              if not ok]
    return {"mcnemar_p": round(mcnemar_p(better, worse), 4), "decision": "ON" if not failed else "OFF",
            "failed": failed}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    parser.add_argument("--model", default="qwen3-vl:8b")
    parser.add_argument("--scenes", type=int, default=10)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--live-check", action="store_true", help="stop when a chat starts on the live CarlEgid")
    args = parser.parse_args()
    plan = load(PLAN)                           # rule R1: no pre-registered plan, no run (PlanError)
    results = []
    with tempfile.TemporaryDirectory() as folder:
        for index, (earlier, now) in enumerate(SCENES[:args.scenes], 1):
            earlier_att, now_att = write_frames(Path(folder), index, earlier, now)
            for kind, question in QUESTIONS.items():
                for arm in ("off", "on"):
                    if args.live_check and live_chats():
                        print("a chat started on the live CarlEgid: stopped", file=sys.stderr)
                        args.out.write_text(json.dumps({"stopped": True, "plan": PLAN, "plan_digest": digest(plan),
                                                         "results": results}, indent=1))
                        return 2
                    msgs = asyncio.run(messages(history(index, earlier_att, now_att, earlier, question), arm == "on"))
                    answer, seconds = ask(args.model, msgs)
                    ok = grade(kind, answer, earlier, now)
                    results.append({"scene": index, "earlier": earlier, "now": now, "question": kind, "arm": arm,
                                    "ok": ok, "seconds": round(seconds, 2), "answer": answer})
                    print(f"{index:2d} {kind:7s} {arm:3s} {'OK ' if ok else 'BAD'} {seconds:5.1f}s  {answer[:110]}")
    summary = {}
    for arm in ("off", "on"):
        for kind in QUESTIONS:
            rows = [r for r in results if r["arm"] == arm and r["question"] == kind]
            summary[f"{arm}/{kind}"] = f"{sum(r['ok'] for r in rows)}/{len(rows)}"
    pairs = {}
    for row in results:
        pairs.setdefault((row["scene"], row["question"]), {})[row["arm"]] = row["ok"]
    summary["on_better"] = sum(1 for p in pairs.values() if p.get("on") and not p.get("off"))
    summary["on_worse"] = sum(1 for p in pairs.values() if p.get("off") and not p.get("on"))
    summary.update(decide(plan, summary["on_better"], summary["on_worse"]))
    args.out.write_text(json.dumps({"model": args.model, "plan": PLAN, "plan_digest": digest(plan),
                                    "summary": summary, "results": results}, indent=1))
    print(json.dumps(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
