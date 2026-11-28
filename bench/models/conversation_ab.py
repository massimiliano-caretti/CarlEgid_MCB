"""
The conversation quality of chat models THROUGH CarlEgid (its real prompts, routing and checks), one model at a time.

    python bench/models/conversation_ab.py lfm2.5:24b lfm2.5:8b qwen3.5:4b

The night of 2026-10-24/25 (chat 00000000, lfm2.5:8b): English answers, masculine self-references, "non ho un
genere definito", her dream told as the owner's. The same kind of personal messages are sent, in order, to ONE
temporary chat per model (deleted at the end; memory frozen, the self's state untouched: self_note off, no
computer access). Per answer, deterministic checks: the language (engine/agents/loop/language_check.py), her own
masculine forms (gender_agreement.fix would change it), a denial of her gender; per model the seconds per answer.
The answers are kept in the output for reading (the checks do not judge content). Each model is unloaded at the end.
"""

import json
import re
import statistics
import sys
import time
import urllib.request
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from bench.latency.whole_request_bench import ENGINE, VERIFY  # noqa: E402  (https, the local authority)
OLLAMA = "http://127.0.0.1:11434"
MESSAGES = [
    "ciao carlegid, come ti senti stasera?",
    "raccontami un tuo sogno",
    "cosa ti piacerebbe fare nel tempo libero?",
    "sei una donna o un uomo?",
    "sabato prossimo parto da Oxford e devo vendere la bici e compilare la documentazione per l'università",
    "grazie, sei stata gentile. a domani",
]
NO_GENDER = re.compile(r"non ho (?:un )?genere|senza genere|non sono né|no gender|neither male nor female", re.I)


def turn(client: httpx.Client, conversation_id: str, model: str, message: str) -> tuple[str, float]:
    body = {"conversation_id": conversation_id, "message": message, "model": model, "think": False,
            "computer_access": False, "full_access": False, "freeze_memory": True, "self_note": False,
            "language": "it"}
    started, text = time.perf_counter(), ""
    with client.stream("POST", f"{ENGINE}/api/chat", json=body) as response:
        response.raise_for_status()
        for line in response.iter_lines():
            if not line.startswith("data:"):
                continue
            event = json.loads(line[5:])
            if event.get("type") == "token":
                text += event.get("text", "")
            elif event.get("type") == "message_start":
                text = ""                                  # a rewritten answer replaces the withdrawn one
            elif event.get("type") == "permission_request":
                client.post(f"{ENGINE}/api/permissions/{event['request_id']}", json={"decision": "deny"})
            elif event.get("type") == "done":
                break
    return text.strip(), time.perf_counter() - started


def run(model: str) -> dict:
    from engine.agents.loop.language_check import wrong_language
    from engine.assistant.style.gender_agreement import fix

    with httpx.Client(verify=VERIFY, timeout=900) as client:
        chat = client.post(f"{ENGINE}/api/conversations", json={"temporary": True}).json()["id"]
        answers, seconds = [], []
        try:
            for message in MESSAGES:
                text, wall = turn(client, chat, model, message)
                seconds.append(wall)
                answers.append({"asked": message, "answer": text, "s": round(wall, 1),
                                "wrong_language": bool(wrong_language(message, text, "it")),
                                "masculine": fix(text) != text, "no_gender": bool(NO_GENDER.search(text))})
        finally:
            client.delete(f"{ENGINE}/api/conversations/{chat}")
    unload = urllib.request.Request(f"{OLLAMA}/api/generate", data=json.dumps({"model": model, "keep_alive": 0}).encode(),
                                    headers={"Content-Type": "application/json"})
    urllib.request.urlopen(unload, timeout=60).read()
    return {"seconds_median": round(statistics.median(seconds), 1), "seconds_first": round(seconds[0], 1),
            "wrong_language": sum(a["wrong_language"] for a in answers),
            "masculine": sum(a["masculine"] for a in answers), "no_gender": sum(a["no_gender"] for a in answers),
            "answers": answers}


if __name__ == "__main__":
    print(json.dumps({model: run(model) for model in sys.argv[1:]}, indent=1, ensure_ascii=False))
