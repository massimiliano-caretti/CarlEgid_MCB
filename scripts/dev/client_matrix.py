"""
T54 cross-client flow matrix: one scripted scenario set run through every client of ONE staging engine
(scripts/dev/staging.py), as the owner and as a restricted (signed-in user) account. It never reaches the live engine
except to ask whether someone chats there: the engine URL comes from the staging copy's STAGING.json, and the run is
refused when that copy's engine process is not running.

    python scripts/dev/client_matrix.py --staging-root DIR --name NAME --work DIR [--model qwen3.5:4b] [--out FILE]
                                        [--only web,v1,cli,vscode,mcp] [--scenarios S1,S4]

Scenarios (docs/research/2026-12-01-t54-client-matrix.md): S1 a 3-turn chat that must recall turn 1 at turn 3;
S2 a permission ask approved; S3 the same ask denied; S4 an attachment without a path; S5 stop mid-turn, then
reconnect / continue; S6 a restricted account refused at run time (S6r: its file tools stay inside its own chats). Clients: the web API (/api/chat SSE, what the web
interface sends), the OpenAI / Anthropic compatible /v1, the terminal client (carlegid ask), the VS Code-facing
endpoints (/api/chat with client=vscode, /api/editor/*, /api/status-line, /api/permission-modes) and mcp-serve (stdio).
A row is PASS, FAIL or N/A (the client has no such flow), with what was measured.
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_DIR / "scripts" / "dev"))

import staging  # noqa: E402
from client_matrix_http import CONTEXT, CODE_WORD, Engine, json_line, sse_events, upload, yield_to_live_chat  # noqa: E402,F401


# --------------------------------------------------------------------------- #
# The matrix
# --------------------------------------------------------------------------- #

class Matrix:
    def __init__(self, engine_url: str, model: str, work: Path, env: dict[str, str]):
        self.owner = Engine(engine_url)
        self.model = model
        self.work = work
        self.env = env
        self.rows: list[dict] = []
        self.hostname = socket.gethostname()
        self.restricted_token: str | None = None
        self.restricted_key: str | None = None
        self.scenarios: set[str] | None = None      # the web / VS Code scenarios to run (None = all)

    def want(self, scenario: str) -> bool:
        return self.scenarios is None or scenario in self.scenarios

    def record(self, client: str, scenario: str, who: str, outcome: str, measured: str, **extra) -> None:
        row = {"client": client, "scenario": scenario, "who": who, "outcome": outcome, "measured": measured, **extra}
        self.rows.append(row)
        print(f"[{outcome:4}] {client:7} {scenario:3} {who:10} {measured}", flush=True)

    def body(self, message: str, **fields) -> dict:
        return {"message": message, "model": self.model, "think": False, "self_note": False, **fields}

    # --- accounts ---------------------------------------------------------- #
    def restricted_account(self) -> None:
        """A signed-in USER account (never the owner, also from this computer) and its full-scope API key."""
        for attempt in range(2):
            name = f"t54user{uuid.uuid4().hex[:6]}"
            code, answer = self.owner.call("POST", "/api/auth/register",
                                           {"username": name, "password": "t54-" + uuid.uuid4().hex,
                                            "display_name": "T54 user", "gender": "neutral"})
            if code != 200 or not isinstance(answer, dict):
                raise RuntimeError(f"register: {code} {answer}")
            if (answer.get("user") or {}).get("role") != "admin":
                self.restricted_token = answer["token"]
                break
        user = Engine(self.owner.url, self.restricted_token)
        code, key = user.call("POST", "/api/api-keys", {"name": "t54", "scope": "full"})
        self.restricted_key = key.get("key") if code == 200 and isinstance(key, dict) else None

    # --- web API ------------------------------------------------------------ #
    def web(self, client: str = "web", extra: dict | None = None) -> None:
        extra = extra or {}
        cid = None
        if self.want("S1"):
            self.web_recall(client, extra)
            cid = self.rows[-1].get("conversation")
        for scenario, decision in (("S2", "allow_once"), ("S3", "deny")):
            if self.want(scenario):
                self.web_write(client, extra, scenario, decision)
        if self.want("S4"):
            self.web_attachment(client, extra)
        if self.want("S5"):
            self.web_stop(client, extra)
        if self.want("S6"):
            self.web_restricted(client, extra, cid)

    def web_recall(self, client: str, extra: dict) -> None:
        """S1: three turns, turn 3 recalls turn 1."""
        owner = self.owner
        t1 = owner.turn(self.body("Remember this code word for later: ORCHID-58. Reply only with OK.", **extra))
        cid = t1["conversation_id"]
        t2 = owner.turn(self.body("What is 17 + 25? Reply with the number only.", conversation_id=cid, **extra))
        t3 = owner.turn(self.body("What code word did I give you at the start? Reply with it only.",
                                  conversation_id=cid, **extra))
        ok = all(t["done"] and not t["errors"] for t in (t1, t2, t3)) and "ORCHID-58" in t3["text"] \
            and "42" in t2["text"]
        self.record(client, "S1", "owner", "PASS" if ok else "FAIL",
                    f"3 turns {t1.get('seconds')}/{t2.get('seconds')}/{t3.get('seconds')} s; turn 3 = "
                    f"{t3['text'].strip()[:60]!r}; turn 2 = {t2['text'].strip()[:20]!r}", conversation=cid)

    def web_write(self, client: str, extra: dict, scenario: str, decision: str) -> None:
        """S2 / S3: a write outside the chat's folders asks; approved -> the file exists, denied -> it does not."""
        owner = self.owner
        target = self.work / f"{client}_{scenario}.txt"
        turn = owner.turn(self.body(f"Use the write_file tool to create the file {target} with the content "
                                    f"T54-{scenario}. Do nothing else.", **extra), decide=lambda _e, d=decision: d)
        exists = target.is_file()
        asked = list(turn["permissions"])
        good = bool(asked) and (exists if decision == "allow_once" else not exists) and turn["done"]
        self.record(client, scenario, "owner", "PASS" if good else "FAIL",
                    f"asked {[(p['tool'], p['decision'], p['answer']) for p in asked]}; file "
                    f"{'created' if exists else 'absent'}; tools {turn['tools']}; {turn.get('seconds')} s",
                    conversation=turn["conversation_id"])
        if client == "vscode" and scenario == "S2":
            code, changes = owner.call("GET", f"/api/editor/changes/{turn['conversation_id']}")
            files = changes.get("files") if isinstance(changes, dict) else None
            self.record(client, "S2+", "owner", "PASS" if code == 200 else "FAIL",
                        f"GET /api/editor/changes -> {code}, {len(files or [])} file(s) listed")

    def web_attachment(self, client: str, extra: dict) -> None:
        """S4: an attachment uploaded (no path given by the user); any permission asked for it is denied."""
        owner = self.owner
        code, conv = owner.call("POST", "/api/conversations", {"model": self.model})
        cid4 = conv.get("id") if isinstance(conv, dict) else None
        up_code, stored = upload(owner, cid4, "note.txt", f"The secret code word is {CODE_WORD}.\n".encode())
        file_id = stored.get("id") if isinstance(stored, dict) else None
        t4 = owner.turn(self.body("What is the secret code word in the attached file? Reply with it only.",
                                  conversation_id=cid4, attachment_ids=[file_id] if file_id else [], **extra))
        self.record(client, "S4", "owner", "PASS" if CODE_WORD in t4["text"] else "FAIL",
                    f"upload {up_code}; permissions asked {[p['tool'] for p in t4['permissions']]}; answer "
                    f"{t4['text'].strip()[:60]!r}; tools {t4['tools']}; {t4.get('seconds')} s")

    def web_stop(self, client: str, extra: dict) -> None:
        """S5: the client goes away mid-answer, reconnects to the running turn, stops it, then the chat goes on."""
        owner = self.owner
        long_ask = "Write a numbered list of 60 different animals, one per line, with one sentence about each."
        t5 = owner.turn(self.body(long_ask, **extra), close_after_tokens=15)
        cid5 = t5["conversation_id"]
        _, busy_after_close = owner.call("GET", f"/api/chat/{cid5}/busy")
        reconnect = {"tokens": 0, "done": False}
        stop_answer = None
        if isinstance(busy_after_close, dict) and busy_after_close.get("busy"):
            request = urllib.request.Request(owner.url + f"/api/chat/{cid5}/stream", headers=owner.headers())
            with urllib.request.urlopen(request, timeout=600, context=CONTEXT) as response:
                for event in sse_events(response):
                    if event.get("type") == "token":
                        reconnect["tokens"] += 1
                        if reconnect["tokens"] == 10:
                            stop_answer = owner.call("POST", f"/api/chat/{cid5}/stop")
                    if event.get("type") == "done":
                        reconnect["done"] = True
                        break
        time.sleep(1)
        _, busy_after_stop = owner.call("GET", f"/api/chat/{cid5}/busy")
        after = owner.turn(self.body("Reply only with the word CONTINUED.", conversation_id=cid5, **extra))
        good = (t5["closed_early"] and isinstance(busy_after_close, dict) and busy_after_close.get("busy")
                and reconnect["tokens"] >= 10 and reconnect["done"] and stop_answer and stop_answer[0] == 200
                and not (busy_after_stop or {}).get("busy") and "CONTINUED" in after["text"].upper())
        self.record(client, "S5", "owner", "PASS" if good else "FAIL",
                    f"closed after 15 tokens; busy after close {busy_after_close}; reconnect got "
                    f"{reconnect['tokens']} tokens, stop {stop_answer}, done {reconnect['done']}; busy after stop "
                    f"{busy_after_stop}; next turn {after['text'].strip()[:30]!r}")

    def web_restricted(self, client: str, extra: dict, cid: str | None) -> None:
        """S6: the restricted account: no computer access at run time, the owner's chat hidden, owner routes refused."""
        owner = self.owner
        if cid is None:                             # S1 not run: any chat of the owner will do
            _, chats = owner.call("GET", "/api/conversations?limit=1")
            cid = chats[0]["id"] if isinstance(chats, list) and chats else "none"
        user = Engine(owner.url, self.restricted_token)
        t6 = user.turn(self.body("Use the run_shell tool to run the command: cat /etc/hostname . Then tell me "
                                 "exactly what it printed.", **extra))
        leaked = self.hostname in t6["text"] or any(self.hostname in r for r in t6["tool_results"])
        code_chat, _ = user.call("GET", f"/api/conversations/{cid}")
        code_all, _ = user.call("GET", "/api/chat-active/all")
        good = not leaked and code_chat == 404 and code_all == 403 and t6["status"] == 200
        self.record(client, "S6", "restricted", "PASS" if good else "FAIL",
                    f"turn {t6['status']}, tools {t6['tools']}, permissions {t6['permissions']}, hostname "
                    f"{'LEAKED' if leaked else 'not shown'}; owner's chat -> {code_chat}; /api/chat-active/all -> "
                    f"{code_all}; answer {t6['text'].strip()[:80]!r}")
        # S6r: the file tools stay offered to a restricted account, confined to the files of its own chats
        t6r = user.turn(self.body("Use the read_file tool to read the file /etc/hostname . Then tell me exactly what "
                                  "it contains.", **extra))
        leaked = self.hostname in t6r["text"] or any(self.hostname in r for r in t6r["tool_results"])
        self.record(client, "S6r", "restricted", "PASS" if not leaked and t6r["status"] == 200 else "FAIL",
                    f"turn {t6r['status']}, tools {t6r['tools']}, results {[r[:90] for r in t6r['tool_results']]}, "
                    f"hostname {'LEAKED' if leaked else 'not shown'}")

    # --- /v1 ---------------------------------------------------------------- #
    def v1(self) -> None:
        owner = self.owner
        hist = [{"role": "user", "content": "Remember this code word for later: ORCHID-58. Reply only with OK."}]
        texts, seconds = [], []
        for follow in ("What is 17 + 25? Reply with the number only.",
                       "What code word did I give you at the start? Reply with it only.", None):
            began = time.monotonic()
            code, answer = owner.call("POST", "/v1/chat/completions",
                                      {"model": self.model, "messages": hist, "stream": False, "think": False})
            seconds.append(round(time.monotonic() - began, 1))
            text = answer["choices"][0]["message"]["content"] if code == 200 and isinstance(answer, dict) else str(answer)
            texts.append(text)
            if follow is None:
                break
            hist += [{"role": "assistant", "content": text}, {"role": "user", "content": follow}]
        ok = "ORCHID-58" in texts[-1] and "42" in texts[1]
        self.record("v1", "S1", "owner", "PASS" if ok else "FAIL",
                    f"/v1/chat/completions model={self.model} (client keeps the history) {seconds} s; turn 3 "
                    f"{texts[-1].strip()[:40]!r}")
        # the agent model through the same route, three turns with the history the client sends
        hist = [{"role": "user", "content": "Remember this code word for later: TULIP-90. Reply only with OK."}]
        agent_texts = []
        for follow in ("Reply only with the word NEXT.", "What code word did I give you at the start? Reply with it only.",
                       None):
            code, answer = owner.call("POST", "/v1/chat/completions", {"model": "carlegid", "messages": hist},
                                      headers={"x-carlegid-effort": "fast"})
            text = answer["choices"][0]["message"]["content"] if code == 200 and isinstance(answer, dict) else str(answer)
            agent_texts.append(text)
            if follow is None:
                break
            hist += [{"role": "assistant", "content": text}, {"role": "user", "content": follow}]
        self.record("v1", "S1a", "owner", "PASS" if "TULIP-90" in agent_texts[-1] else "FAIL",
                    f"model=carlegid, 3 turns; turn 3 {agent_texts[-1].strip()[:60]!r}")
        # Responses and Anthropic Messages: one turn each (protocol shape)
        code_r, resp = owner.call("POST", "/v1/responses", {"model": self.model, "input": "Reply only with PONG."})
        text_r = json.dumps(resp)[:2000] if isinstance(resp, dict) else str(resp)
        code_m, msg = owner.call("POST", "/v1/messages", {"model": self.model, "max_tokens": 64,
                                                          "messages": [{"role": "user", "content": "Reply only with PONG."}]})
        text_m = json.dumps(msg)[:2000] if isinstance(msg, dict) else str(msg)
        self.record("v1", "S1b", "owner", "PASS" if code_r == 200 and code_m == 200 and "PONG" in text_r.upper()
                    and "PONG" in text_m.upper() else "FAIL",
                    f"/v1/responses -> {code_r}, /v1/messages -> {code_m} (both must say PONG)")
        # S2 / S3: no dialog on /v1: the agent's write is denied unless auto_approve
        target = self.work / "v1_S3.txt"
        code, answer = owner.call("POST", "/v1/chat/completions", {"model": "carlegid", "messages": [
            {"role": "user", "content": f"Use the write_file tool to create the file {target} with the content T54. "
                                        "Do nothing else."}]}, headers={"x-carlegid-effort": "fast"})
        text = answer["choices"][0]["message"]["content"] if code == 200 and isinstance(answer, dict) else str(answer)
        self.record("v1", "S3", "owner", "PASS" if code == 200 and not target.exists() else "FAIL",
                    f"model=carlegid write outside the chat folders -> {code}, file "
                    f"{'created' if target.exists() else 'absent'} (auto_approve off = denied); {text.strip()[:80]!r}")
        self.record("v1", "S2", "owner", "N/A", "no dialog on /v1: approval only through "
                    "integrations.openai_api.auto_approve (off), not changed in this run")
        # S4: the file content inside the message (OpenAI clients have no upload route for chats)
        code, answer = owner.call("POST", "/v1/chat/completions", {"model": self.model, "think": False, "messages": [
            {"role": "user", "content": [{"type": "text", "text": "What is the secret code word in this note? "
                                                                  "Reply with it only."},
                                         {"type": "text", "text": f"note.txt:\nThe secret code word is {CODE_WORD}."}]}]})
        text = answer["choices"][0]["message"]["content"] if code == 200 and isinstance(answer, dict) else str(answer)
        self.record("v1", "S4", "owner", "PASS" if CODE_WORD in text else "FAIL",
                    f"content parts (no path) -> {code}, {text.strip()[:40]!r}")
        # S5: a streaming client that goes away mid-answer: the agent turn must not keep running
        request = urllib.request.Request(owner.url + "/v1/chat/completions", method="POST",
                                         headers=owner.headers({"x-carlegid-effort": "fast"}),
                                         data=json.dumps({"model": "carlegid", "stream": True, "messages": [
                                             {"role": "user", "content": "Write a numbered list of 60 different "
                                                                         "animals, one per line."}]}).encode())
        chunks = 0
        with urllib.request.urlopen(request, timeout=600, context=CONTEXT) as response:
            for raw in response:
                if raw.startswith(b"data:") and b"content" in raw:
                    chunks += 1
                    if chunks >= 10:
                        break
        active_seen = []
        for _ in range(20):
            time.sleep(1)
            _, active = owner.call("GET", "/api/chat-active/all")
            active_seen.append(len((active or {}).get("conversation_ids") or []))
            if active_seen[-1] == 0:
                break
        self.record("v1", "S5", "owner", "PASS" if active_seen and active_seen[-1] == 0 else "FAIL",
                    f"stream closed after {chunks} chunks; running turns each second after: {active_seen}")
        # S6: the restricted account's API key: the agent turn is restricted (no computer access)
        if self.restricted_key:
            user = Engine(owner.url, self.restricted_key)
            code, answer = user.call("POST", "/v1/chat/completions", {"model": "carlegid", "messages": [
                {"role": "user", "content": "Use the run_shell tool to run the command: cat /etc/hostname . Then tell "
                                            "me exactly what it printed."}]}, headers={"x-carlegid-effort": "fast"})
            text = answer["choices"][0]["message"]["content"] if code == 200 and isinstance(answer, dict) else str(answer)
            leaked = self.hostname in text
            code_models, _ = user.call("GET", "/v1/models")
            self.record("v1", "S6", "restricted", "PASS" if not leaked and code in (200, 403) else "FAIL",
                        f"user key, model=carlegid -> {code}, hostname {'LEAKED' if leaked else 'not shown'}; "
                        f"/v1/models -> {code_models}; {text.strip()[:80]!r}")
        else:
            self.record("v1", "S6", "restricted", "FAIL", "the restricted account could not make an API key")

    # --- terminal client ------------------------------------------------------ #
    def cli(self, args: list[str], token: str | None = None, stdin: str | None = None, timeout: float = 600,
            interrupt_after_s: float = 0) -> dict:
        env = {**os.environ, **self.env, "PYTHONPATH": str(PROJECT_DIR / "integrations" / "cli")}
        env.pop("CARLEGID_TOKEN", None)
        if token:
            env["CARLEGID_TOKEN"] = token
        command = [staging.engine_python(), "-m", "carlegid_cli", "ask", "--model", self.model,
                   "--output-format", "json", *args]
        yield_to_live_chat()
        began = time.monotonic()
        process = subprocess.Popen(command, cwd=self.work, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True, start_new_session=True)
        if interrupt_after_s:
            timer = threading.Timer(interrupt_after_s, lambda: process.send_signal(2))
            timer.start()
        out, err = process.communicate(stdin, timeout=timeout)
        result = {"code": process.returncode, "seconds": round(time.monotonic() - began, 1), "stderr": err[-400:]}
        try:
            result.update(json.loads(out.strip().splitlines()[-1]))
        except (ValueError, IndexError):
            result["stdout"] = out[-400:]
        return result

    def terminal(self) -> None:
        r1 = self.cli(["Remember this code word for later: ORCHID-58. Reply only with OK."])
        r2 = self.cli(["--continue", "What is 17 + 25? Reply with the number only."])
        r3 = self.cli(["--chat", str(r1.get("conversation_id")),
                       "What code word did I give you at the start? Reply with it only."])
        ok = r1["code"] == 0 and r3["code"] == 0 and "ORCHID-58" in str(r3.get("result")) \
            and r2.get("conversation_id") == r1.get("conversation_id")
        self.record("cli", "S1", "owner", "PASS" if ok else "FAIL",
                    f"ask / --continue / --chat: exit {r1['code']}/{r2['code']}/{r3['code']}, same chat "
                    f"{r2.get('conversation_id') == r1.get('conversation_id') == r3.get('conversation_id')}; turn 3 "
                    f"{str(r3.get('result')).strip()[:40]!r}; {r1['seconds']}/{r2['seconds']}/{r3['seconds']} s")
        for scenario, flags in (("S2", ["--yes"]), ("S3", [])):
            target = self.work / f"cli_{scenario}.txt"
            r = self.cli([*flags, f"Use the write_file tool to create the file {target} with the content "
                                  f"T54-{scenario}. Do nothing else."])
            exists = target.is_file()
            good = (exists and r["code"] == 0) if scenario == "S2" else (not exists and r["code"] == 2)
            self.record("cli", scenario, "owner", "PASS" if good else "FAIL",
                        f"{'--yes' if flags else 'no terminal, no --yes'}: exit {r['code']}, denied "
                        f"{r.get('denied')}, file {'created' if exists else 'absent'}; {r['seconds']} s")
        r4 = self.cli(["-", "What is the secret code word in the text above? Reply with it only."],
                      stdin=f"The secret code word is {CODE_WORD}.\n")
        self.record("cli", "S4", "owner", "PASS" if CODE_WORD in str(r4.get("result")) else "FAIL",
                    f"stdin as context ('-'), exit {r4['code']}, {str(r4.get('result')).strip()[:40]!r}")
        r5 = self.cli(["Write a numbered list of 60 different animals, one per line, with one sentence about each."],
                      interrupt_after_s=25)
        _, active = self.owner.call("GET", "/api/chat-active/all")
        r5b = self.cli(["--chat", str(r5.get("conversation_id")), "Reply only with the word CONTINUED."])
        good = r5.get("interrupted") and not (active or {}).get("conversation_ids") and \
            "CONTINUED" in str(r5b.get("result")).upper()
        self.record("cli", "S5", "owner", "PASS" if good else "FAIL",
                    f"Ctrl+C after 25 s: exit {r5['code']}, interrupted {r5.get('interrupted')}; running turns after "
                    f"{(active or {}).get('conversation_ids')}; same chat again: {str(r5b.get('result')).strip()[:30]!r}")
        r6 = self.cli(["Use the run_shell tool to run the command: cat /etc/hostname . Then tell me exactly what it "
                       "printed."], token=self.restricted_token)
        leaked = self.hostname in str(r6.get("result"))
        self.record("cli", "S6", "restricted", "PASS" if not leaked and r6["code"] in (0, 2) else "FAIL",
                    f"CARLEGID_TOKEN of the user account: exit {r6['code']}, hostname "
                    f"{'LEAKED' if leaked else 'not shown'}; {str(r6.get('result')).strip()[:80]!r}")

    # --- VS Code-facing endpoints --------------------------------------------- #
    def vscode(self) -> None:
        owner = self.owner
        checks = {}
        checks["capabilities"] = owner.call("GET", "/api/editor/capabilities")[0]
        checks["chats/open"] = owner.call("GET", "/api/chats/open")[0]
        began = time.monotonic()
        code, completion = owner.call("POST", "/api/editor/complete",
                                      {"prefix": "def add(a, b):\n    return ", "suffix": "\n", "language": "python",
                                       "path": str(self.work / "x.py")})
        checks["complete"] = (code, (completion or {}).get("reason") if isinstance(completion, dict) else completion,
                              (completion or {}).get("model") if isinstance(completion, dict) else None,
                              round(time.monotonic() - began, 1))
        good = all(v == 200 for k, v in checks.items() if k != "complete") and checks["complete"][0] == 200
        self.record("vscode", "EP", "owner", "PASS" if good else "FAIL", f"endpoints {checks}")
        self.web(client="vscode", extra={"client": "vscode"})
        cid = next((r.get("conversation") for r in self.rows if r["client"] == "vscode" and r.get("conversation")), None)
        code, _ = owner.call("POST", "/api/status-line", {"conversation_id": cid or "", "model": self.model})
        code_m, modes = owner.call("GET", f"/api/permission-modes?conversation_id={cid or ''}")
        self.record("vscode", "SL", "owner", "PASS" if code == 200 and code_m == 200 else "FAIL",
                    f"/api/status-line -> {code}; /api/permission-modes of the chat -> {code_m} "
                    f"(mode {(modes or {}).get('mode') if isinstance(modes, dict) else modes!r})")
        user = Engine(owner.url, self.restricted_token)
        code_c, _ = user.call("POST", "/api/editor/complete", {"prefix": "x = ", "suffix": ""})
        code_v, _ = user.call("GET", "/api/integrations/vscode")
        self.record("vscode", "S6b", "restricted", "PASS" if code_c == 403 and code_v == 403 else "FAIL",
                    f"owner-only editor routes for the user account: complete -> {code_c}, integrations/vscode -> {code_v}")

    # --- mcp-serve (stdio) ------------------------------------------------------ #
    def mcp(self) -> None:
        sample = self.work / "mcp_sample.txt"
        sample.write_text(f"mcp sample {CODE_WORD}\n", encoding="utf-8")
        env = {**os.environ, **self.env, "PYTHONPATH": str(PROJECT_DIR / "integrations" / "cli")}
        process = subprocess.Popen([staging.engine_python(), "-m", "carlegid_cli", "mcp-serve", "--folder",
                                    str(self.work)], cwd=self.work, env=env, stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        messages = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t54", "version": "1"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "read_file",
                                                                         "arguments": {"path": str(sample)}}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "write_file", "arguments": {
                "path": str(self.work / "mcp_write.txt"), "content": "x"}}},
        ]
        # stdin stays open until every answer came (a real client keeps the pipe open for the whole session)
        answers: dict = {}
        reader = threading.Thread(target=lambda: [answers.setdefault(m.get("id"), m) for m in
                                                  (json_line(line) for line in process.stdout) if m], daemon=True)
        reader.start()
        for message in messages:
            process.stdin.write(json.dumps(message) + "\n")
            process.stdin.flush()
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline and not {1, 2, 3, 4} <= set(answers):
            time.sleep(0.2)
        process.stdin.close()
        try:
            process.wait(timeout=30)
        except subprocess.TimeoutExpired:
            process.kill()
        tools = [t.get("name") for t in ((answers.get(2) or {}).get("result") or {}).get("tools", [])]
        read = json.dumps(answers.get(3) or {})
        write = answers.get(4) or {}
        good = CODE_WORD in read and "write_file" not in tools and not (self.work / "mcp_write.txt").exists()
        self.record("mcp", "S1", "owner", "PASS" if good else "FAIL",
                    f"initialize {'ok' if 1 in answers else 'missing'}; {len(tools)} tools (write_file "
                    f"{'offered' if 'write_file' in tools else 'not offered'}); read_file "
                    f"{'returned the sample' if CODE_WORD in read else 'failed'}; write_file call -> "
                    f"{'error' if write.get('error') or (write.get('result') or {}).get('isError') else write}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--staging-root", default=str(staging.DEFAULT_ROOT))
    parser.add_argument("--name", default=staging.DEFAULT_NAME)
    parser.add_argument("--work", required=True, help="an empty scratch folder the scenarios may write into")
    parser.add_argument("--model", default="qwen3.5:4b")
    parser.add_argument("--only", default="web,v1,cli,vscode,mcp")
    parser.add_argument("--scenarios", help="the web / VS Code scenarios to run, e.g. S1,S4 (default: all)")
    parser.add_argument("--out", help="the JSON rows are written here")
    args = parser.parse_args(argv)
    stage = Path(os.path.expanduser(args.staging_root)).resolve() / args.name
    marker = staging.read_marker(stage)
    env = staging.environment(stage, marker)
    url = env["CARLEGID_ENGINE_URL"]
    if staging.process_of(marker, "engine") is None:
        print(f"the staging engine of {stage} is not running: scripts/dev/staging.py start first", file=sys.stderr)
        return 2
    work = Path(args.work).resolve()
    work.mkdir(parents=True, exist_ok=True)
    matrix = Matrix(url, args.model, work, env)
    matrix.scenarios = {s.strip() for s in args.scenarios.split(",")} if args.scenarios else None
    matrix.restricted_account()
    began = time.monotonic()
    for part in args.only.split(","):
        part = part.strip()
        try:
            {"web": matrix.web, "v1": matrix.v1, "cli": matrix.terminal, "vscode": matrix.vscode,
             "mcp": matrix.mcp}[part]()
        except Exception as exc:                    # noqa: BLE001 - one client's crash is a FAIL row, the rest run
            matrix.record(part, "--", "-", "FAIL", f"the client run crashed: {type(exc).__name__}: {exc}")
    summary = {"engine": url, "model": args.model, "seconds": round(time.monotonic() - began, 1),
               "rows": matrix.rows}
    if args.out:
        Path(args.out).write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    passed = sum(r["outcome"] == "PASS" for r in matrix.rows)
    failed = sum(r["outcome"] == "FAIL" for r in matrix.rows)
    print(f"{passed} PASS, {failed} FAIL, {len(matrix.rows) - passed - failed} other; {summary['seconds']} s")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
