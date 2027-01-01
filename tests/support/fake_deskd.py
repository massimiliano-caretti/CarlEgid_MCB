"""
A stand-in for carlegid-deskd (docs/DESKD.md) speaking its protocol on the inherited descriptors, for the engine
side's tests (tests/unit/tools/desktop/test_deskd_client.py): no X server, nothing typed or clicked anywhere. The
actions it receives are appended, one JSON line each, to the file named by --log.

    fake_deskd.py --mode MODE --log FILE --ctl N --act N --held N --frames N

  ok           HELLO with the right token and pid; PING -> PONG, STOP -> STOP_ACK, actions -> DONE ok
  bad_token    HELLO with another token            bad_pid      HELLO with another pid
  exit_early   exits before HELLO                  mute         HELLO, then never answers on ctl (a hang)
  slow_action  every action takes 5 s, unless a STOP comes first (then DONE "stopped")
"""

from __future__ import annotations

import argparse
import json
import mmap
import os
import socket
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from engine.tools.desktop import deskd_proto as proto  # noqa: E402

NAMES = {proto.MOVE: "move", proto.CLICK: "click", proto.TYPE: "type", proto.KEYS: "keys", proto.DRAG: "drag",
         proto.SCROLL: "scroll"}


def main() -> int:
    parser = argparse.ArgumentParser()
    for name in ("ctl", "act", "held", "frames"):
        parser.add_argument(f"--{name}", type=int, required=True)
    parser.add_argument("--mode", default="ok")
    parser.add_argument("--log", required=True)
    options = parser.parse_args()
    if options.mode == "exit_early":
        return 3
    ctl = socket.socket(fileno=options.ctl)
    act = socket.socket(fileno=options.act)
    page = mmap.mmap(options.held, proto.PAGE, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE)
    token = bytes(page[proto.OFF_TOKEN:proto.OFF_TOKEN + 32])
    if options.mode == "bad_token":
        token = bytes(32)
    pid = os.getpid() + (1 if options.mode == "bad_pid" else 0)
    epoch = [1]
    stopped = threading.Event()
    hello = proto.HELLO_BODY.pack(0, 0, 0x3F, pid, token, b"fake", 5, 4, 1920, 1080)
    ctl.send(proto.encode(proto.HELLO, 0, epoch[0], hello))

    def serve_ctl() -> None:
        while True:
            data = ctl.recv(proto.CTL_MAX)
            if not data:
                os._exit(0)
            if options.mode == "mute":
                continue
            header, _body = proto.decode(data)
            now = time.monotonic_ns()
            if header.kind == proto.PING:
                ctl.send(proto.encode(proto.PONG, header.seq, epoch[0], proto.PONG_BODY.pack(0, 0, now)))
            elif header.kind == proto.STOP:
                epoch[0] += 1
                stopped.set()
                body = proto.STOP_ACK_BODY.pack(0, 0, 0, now, time.monotonic_ns())
                ctl.send(proto.encode(proto.STOP_ACK, header.seq, epoch[0], body))
            elif header.kind == proto.RESUME:
                ctl.send(proto.encode(proto.RESUMED, header.seq, epoch[0]))
            elif header.kind == proto.SHUTDOWN:
                ctl.send(proto.encode(proto.BYE, header.seq, epoch[0]))
                os._exit(0)

    threading.Thread(target=serve_ctl, daemon=True).start()
    with open(options.log, "a", encoding="utf-8") as log:
        while True:
            data = act.recv(proto.ACT_MAX)
            if not data:
                return 0
            header, body = proto.decode(data)
            status, text = proto.OK, ""
            if header.epoch != epoch[0]:
                status, text = proto.STALE_EPOCH, "old epoch"
            elif options.mode == "slow_action":
                stopped.clear()
                status, text = (proto.STOPPED, "stopped") if stopped.wait(5) else (proto.OK, "")
            log.write(json.dumps({"kind": NAMES.get(header.kind, header.kind), "epoch": header.epoch,
                                  "status": status, "body": body.hex()}) + "\n")
            log.flush()
            done = proto.DONE_BODY.pack(status, 0, 1, 0, 0, time.monotonic_ns()) + text.encode()
            act.send(proto.encode(proto.DONE, header.seq, epoch[0], done))


if __name__ == "__main__":
    raise SystemExit(main())
