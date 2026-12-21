"""
The PipeWire frame reader of the GNOME portal capture (screen_portal.py, DESK-06), run as a separate program by this
computer's own Python that has GStreamer's introspection (/usr/bin/python3 with gi + Gst on most Linux desktops): it
imports only the standard library and gi, never the engine's packages.

    python3 -I portal_frames.py --fd 3 --node 57         the portal's PipeWire remote (inherited fd) and stream node
    python3 -I portal_frames.py --test 320x200            a GStreamer test pattern instead (the tests: no PipeWire)

It keeps ONLY the newest frame (appsink: one buffer, older ones dropped). On stdin, one byte per request:
  b"g"  the newest frame if it is newer than the last one sent, else SAME (PipeWire sends frames on damage only)
  b"f"  the newest frame even if it was already sent
  b"q"  end
Each answer is a 24-byte header, little-endian: 4-byte kind (FRAM, SAME, GONE, ERR!), width, height, stride, length
(u32 each), then `length` bytes: BGRx pixels for FRAM, a UTF-8 reason for GONE / ERR!. GONE: the stream ended (the
window was closed, the monitor unplugged, the share revoked).
"""

from __future__ import annotations

import argparse
import struct
import sys

HEADER = struct.Struct("<4sIIII")
FRAME, SAME, GONE, ERROR = b"FRAM", b"SAME", b"GONE", b"ERR!"
PULL_TIMEOUT_NS = 200_000_000                     # a forced first frame waits this long for the stream to deliver


def pipeline_text(fd: int, node: int, test: str) -> str:
    if test:
        width, height = (int(part) for part in test.split("x"))
        source = f"videotestsrc is-live=true pattern=ball ! video/x-raw,width={width},height={height},framerate=10/1"
    else:
        source = f"pipewiresrc fd={fd} path={node} do-timestamp=true keepalive-time=1000 always-copy=true"
    return (f"{source} ! videoconvert ! video/x-raw,format=BGRx ! "
            "appsink name=sink max-buffers=1 drop=true sync=false emit-signals=false")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fd", type=int, default=-1)
    parser.add_argument("--node", type=int, default=0)
    parser.add_argument("--test", default="")
    options = parser.parse_args()
    out = sys.stdout.buffer

    def answer(kind: bytes, width: int = 0, height: int = 0, stride: int = 0, data: bytes = b"") -> None:
        out.write(HEADER.pack(kind, width, height, stride, len(data)) + data)
        out.flush()

    try:
        import gi

        gi.require_version("Gst", "1.0")
        from gi.repository import Gst
    except (ImportError, ValueError) as exc:
        answer(ERROR, data=f"GStreamer introspection is missing: {exc}".encode())
        return 1
    Gst.init(None)
    try:
        pipeline = Gst.parse_launch(pipeline_text(options.fd, options.node, options.test))
    except Exception as exc:                          # no pipewiresrc plugin, a bad node
        answer(ERROR, data=f"the PipeWire pipeline cannot start: {exc}".encode())
        return 1
    sink = pipeline.get_by_name("sink")
    bus = pipeline.get_bus()
    pipeline.set_state(Gst.State.PLAYING)
    last = None                                       # (width, height, stride, bytes) of the newest frame
    sent = True
    try:
        while True:
            request = sys.stdin.buffer.read(1)
            if not request or request == b"q":
                return 0
            message = bus.pop_filtered(Gst.MessageType.EOS | Gst.MessageType.ERROR)
            if message is not None:
                reason = "the stream ended" if message.type == Gst.MessageType.EOS else str(message.parse_error()[0])
                answer(GONE, data=reason.encode("utf-8", "replace"))
                return 0
            sample = sink.emit("try-pull-sample", PULL_TIMEOUT_NS if last is None else 0)
            if sample is not None:
                caps = sample.get_caps().get_structure(0)
                width, height = caps.get_value("width"), caps.get_value("height")
                buffer = sample.get_buffer()
                ok, info = buffer.map(Gst.MapFlags.READ)
                if ok:
                    try:
                        data = bytes(info.data)
                    finally:
                        buffer.unmap(info)
                    stride = len(data) // height if height else width * 4
                    last, sent = (width, height, stride, data), False
            if last is None:
                answer(SAME)
            elif request == b"f" or not sent:
                answer(FRAME, *last[:3], data=last[3])
                sent = True
            else:
                answer(SAME)
    finally:
        pipeline.set_state(Gst.State.NULL)


if __name__ == "__main__":
    raise SystemExit(main())
