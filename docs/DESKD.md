# carlegid-deskd: the desktop agent's helper

`carlegid-deskd` is a small Rust program (`native/carlegid_deskd/`) that carries the hot paths of the real-time
desktop agent (DESK) on X11 and XWayland: input, the stop, the owner's takeover and screen capture. The engine starts
it only while a desktop session needs it, talks to it over inherited sockets and shared memory, and releases
everything by itself if it hangs or dies. Without the binary, or without an X display, the desktop tools keep
today's path (xdotool, ydotool or pyautogui, `engine/tools/desktop/backends.py`) unchanged.

Its design comes from a study of another desktop agent's Rust code (read as a description of ideas only, nothing
copied) and was fixed before measuring; this page describes what was built, where it differs from the study, the
experimental checks run first, and the measured results.

## 1. When it runs

- Only with `desktop_agent.enabled` on (off by default) and a desktop session open (DESK-02, `session.py`). Nothing
  of it is imported or started otherwise: the start-up module set is identical with and without it (checked against
  the previous commit: 2030 modules built, 2661 started, the same names).
- The first desktop action of a session spawns it (`deskd_route.start_for`, about 2-3 ms to its HELLO); the
  session's end stops it (inputs released first, then `SHUTDOWN`). No helper outlives its session.
- It exits by itself when the engine goes: end of file on its control socket, or its parent changes (polled every
  50 ms). Before exiting it releases every key and button it holds and gives back its scratch keycodes.
- X11 or XWayland only (`DISPLAY` must be set). On a Wayland session the helper reaches XWayland windows only, like
  xdotool. Native Wayland windows (PipeWire capture through the ScreenCast portal, input through the RemoteDesktop
  portal / libei) are not part of this step: see "Not done yet".

## 2. Building it

```bash
python scripts/install/build_deskd.py          # cargo build --release --locked, into ~/.local/share/carlegid/deskd/
python scripts/install/build_deskd.py --check  # built? from today's source?
```

It needs Rust's `cargo` (https://rustup.rs). The first build downloads the crates pinned in `Cargo.lock` from
crates.io: x11rb and x11rb-protocol 0.14.0 (MIT OR Apache-2.0), rustix 1.1.6, linux-raw-sys 0.12.1, bitflags 2.13.2,
gethostname 1.1.0 (about 4.2 MB of `.crate` files, most of it linux-raw-sys's generated bindings; licenses in
docs/THIRD_PARTY_NOTICES.md). Cargo's build folder is `~/.cache/carlegid/deskd-target`; nothing is written into the
repository. The binary is about 0.6 MB, statically linked Rust over the system's libc. A build info file next to
it records the source's SHA-256, so the doctor can tell a helper built from an older source.

The doctor shows a "Desktop" row only while `desktop_agent` is on: ready (with its version), not built yet (the
command above), or built for another version (rebuild it). `CARLEGID_DESKD_BIN` points the engine at another
binary (the benches use the crate's own build).

## 3. Process model and trust

- The engine creates two `SOCK_SEQPACKET` socketpairs (`ctl` for PING / STOP / RESUME / SHUTDOWN, `act` for actions
  and captures) and two memfds (the 4 KiB held page, the frame ring) BEFORE the spawn; the helper inherits exactly
  these four descriptors. There is no filesystem socket and no listener: nothing else can connect.
- The engine writes a 32-byte random token into the held page; the helper echoes it in `HELLO` with its pid, which
  the engine compares with the child it spawned. The helper checks that the peer of `ctl` is its parent process and
  of its own user (`SO_PEERCRED`), sets `no_new_privs`, closes every other descriptor and gets a minimal environment
  (`DISPLAY`, `XAUTHORITY`, `LANG`, `LC_ALL`, `XDG_RUNTIME_DIR`; `CARLEGID_DESKD_TRACE=1` only when the engine runs
  with `CARLEGID_DESKD_TRACE` naming an absolute file, see "Takeover" in §5).
- No network code: its only connections are to the X server named by `DISPLAY` (an action connection, a monitor
  connection, an emergency connection), opened at start so a stop never waits for a connection.

## 4. Protocol

Every message starts with a 16-byte little-endian header: magic `CE`, protocol major (1), type, flags, reserved,
sequence number, epoch (`engine/tools/desktop/deskd_proto.py` and `src/proto.rs` are the two sides). Each body is
one fixed struct, plus at most one UTF-8 string at the end.

The **epoch** is the fence of every stop: a `STOP` or a takeover bumps the helper's epoch before anything else; every
action carries the epoch current when the engine DECIDED it, and the helper refuses an older one (`STALE_EPOCH`)
without touching X. Inside a long typing the epoch is checked before every character.

## 5. Hot paths as built

**Input (XTest).** The keyboard map is read once and kept until a `MappingNotify`; the active XKB group and Caps Lock
are read once per action. A character not on the layout is bound to a vacant keycode with the keysym in every column
(so neither Shift nor Caps Lock nor a group can alter it: `È` stays `È`); up to 16 such scratch keycodes are kept
for the session (least recently used reused), recorded in the held page and given back at the end. Each character's
modifier presses, tap and releases are written in one buffer and one flush: a stop can never fall between a press
and its release. Doubled letters get a server-side gap through XTest's `delay` field (default 2 ms, one server
timestamp tick; §7.4), never a client sleep. A newline is Return (Shift+Return on request). A round trip every 8
characters keeps the server's backlog short, so a stop's release is not queued behind a long typing. Before a click
the pointer is compared with where the helper put it: more than 2 px away (someone moved it) and the click is
refused (`DRIFT`). Every press is listed in the held page BEFORE it is sent and removed after its release is flushed.

**Stop.** The control thread bumps the epoch, takes the action connection (the action thread checks the epoch before
each character and lets it go within one character; at most 2 ms), and releases in ONE round trip: the held page in
reverse press order, then every key and button the helper has ever pressed (releasing one that is not down does
nothing, §7.3), then a round trip so the server has processed them all; only then `STOP_ACK` (with the helper's
receive and done times). If the action thread does not let go within 2 ms, the release goes through the emergency
connection, the ack says "partial", and full sweeps that also read the XTEST devices' real state follow at +20 and
+60 ms.

**Takeover.** A monitor thread selects XI2 raw key / button presses and motion on the master devices. Only the XTEST
slaves of the master the helper injects through can be "ours"; any other device (the owner's keyboard and mouse,
another master's XTEST devices) is foreign. A raw press or motion from our own XTEST devices must be the NEXT entry
of the echo ledger (presses and motions the helper sent, in order); otherwise it is foreign injection (xdotool,
another program). The monitor thread itself bumps the epoch, releases (as STOP), then sends `TAKEOVER`; the helper
stays paused (every action refused with `PAUSED`) until the engine sends `RESUME`, never by itself. Relative mouse
motion has a dead band (6 px within 250 ms); absolute devices (tablets, touch) count at once. A repeat-flagged
press from a foreign device is ignored (its first press counted); from our own devices only while the helper holds a
chord on purpose, because otherwise it is a foreign press of a key the helper holds at that instant (the server
interleaves other clients' requests between ours, and the press of a key already down comes repeat-flagged).
The raw events are selected, and the server has processed the selection, BEFORE the helper sends `HELLO`: the server
delivers a raw event only to the clients that had selected it when it processed the input, so an action of ours
processed earlier would never come back and would leave the ledger waiting for it (the cause of the 2026-12-21
"foreign XTest" refusals, §8). With `CARLEGID_DESKD_TRACE=/absolute/file` in the engine's environment (off by
default), every foreign-XTest takeover also appends one JSON line to that file, written after the release: the
event, the ledger's pending entries, the last 32 raw events (key codes only of the helper's own devices).

**Capture.** MIT-SHM `AttachFd` on the engine's frame memfd: the X server writes the screen straight into a 3-slot
ring the engine reads without a copy (BGRX). DAMAGE on the root (bounding box) tells whether anything changed since
the last frame: if not, the answer is `UNCHANGED` after one round trip, and nothing is grabbed. RandR screen changes
bump a layout generation; an action can carry the generation of its observation and is refused when it is stale.
Since DESK-06 a capture may name a rectangle (a window, a region, a monitor): only it is read, `UNCHANGED` then means
nothing changed inside it, and a rectangle not wholly on the screen is refused (the engine clips first; the helper
never widens nor clips). The one round trip that collects DAMAGE is a `GetGeometry` of the root, so a resolution
change is seen on the capture itself: the layout generation goes up and the old size is never used (a screen larger
than the ring: refused). At open, one discarded grab warms slot 0: the X server's first write into a fresh mapping
of the ring pays a page fault per 4 KiB page, measured 3.6-5.3 ms for 1080p, 1.5 ms after (§8).

**Dead man.** While the held page lists a held input the engine pings every 20 ms (100 ms otherwise); if the helper
holds something and hears nothing for 300 ms it releases, pauses and says `DEADMAN`.

## 6. The engine side

| Module | Role |
|---|---|
| `deskd_client.py` | spawn, handshake, actions, the synchronous `stop()` (callable from any thread), the watchdog |
| `deskd_release.py` | the engine's own release on its own Xlib connection (ctypes libX11 + libXtst), from the held page |
| `deskd_route.py` | which path the tools' input takes; started per session; STOP on a cancelled turn |
| `deskd_build.py` | built? current? (the doctor and the build script) |
| `deskd_proto.py` | the wire format and the held page |
| `backends.py` (hook) | `click`, `type_text`, `press_keys` go to the helper while a session on this display uses it |
| `deskd_screenshot.py` | take_screenshot through the helper (`desktop_agent.screenshot_helper`, off): its grab, then a JPEG |
| `capture_stream.py`, `capture_backends.py`, `x11_screen.py` | DESK-06's continuous capture (§12) |
| `screen_portal.py`, `portal_frames.py` | its GNOME Wayland backend: ScreenCast portal + PipeWire (not verified live) |
| `frame_encode.py` | BGRX to a picture, JPEG or fast PNG (measured in §12) |

The watchdog declares the helper hung when a PONG is 50 ms late with nothing pending on the socket; `stop()`
declares it hung when its `STOP_ACK` is 20 ms late. Either way the engine SIGKILLs it (so it can send nothing more)
and releases on its own X connection: held inputs, the touched keys still down, the touched buttons, the scratch
keycodes, then `XSync`, repeated at +20 and +60 ms. That connection chains its own Xlib error handlers and requires
`XSetIOErrorExitHandler` (libX11 1.7+): a broken display never ends the engine.

Once a session uses the helper it never silently falls back: a takeover pauses it, a helper that hung or died ends
with an error for the action. `take_screenshot` uses the helper's capture only with `desktop_agent.screenshot_helper`
on and a session on this display (§12); otherwise it keeps mss and its PNG, unchanged.

## 7. Experimental checks done first (private Xvfb only)

`scripts/bench/desktop_deskd_checks.py`, raw result
[`2026-12-20_003142_xvfb_deskd_checks.jsonl`](../eval/results/desk-00/2026-12-20_003142_xvfb_deskd_checks.jsonl)
(Xvfb 1920x1080, the GTK 4 fixture app, private D-Bus). The study's numbering:

| # | Question | Answer here |
|---|---|---|
| 1 | Xwayland's EI portal on GNOME: does XTest reach native windows, do our events come back as seat events? | not run: the owner's GNOME session (DESK-L1) |
| 2 | Does the XTEST keyboard honour its OWN `RepeatKeys` (autorepeat off for synthetic keys only)? | **no**: a key held 1.2 s typed 15 characters with the XTEST device's repeat on and 15 with it off; with the MASTER keyboard's repeat off, 1. The master is shared with the owner's keyboard, so the helper never touches autorepeat (§9) |
| 3 | Is an XTest release of a key / button that is not down ignored? | **yes**: no application event, nothing down afterwards (the server still emits raw release events, which the monitor does not select) |
| 4 | Smallest safe doubled-letter gap | GTK 4: 0 ms already exact (10 of 10 at 0, 1, 2, 5, 18 ms on 13 doubled letters); the default stays 2 ms (one server timestamp tick) for toolkits not measured (Qt, Chromium: none runs in the private display) |
| 5 | Settle time after a scratch keysym is bound | GTK 4: 0 ms already exact (10 of 10 at 0, 5, 34 ms on `ÀÈÉÌÒÙàèéìòùçñß€`); the default is 5 ms, paid once per new symbol |
| 6 | Is DAMAGE complete for the captured region (Xvfb)? | **yes**: 60 random rounds, 22 frames, 38 UNCHANGED; 0 changed pixels outside the reported rectangle, 0 wrong UNCHANGED. mutter's XWayland: DESK-L1 |
| 7 | mutter's `IdleMonitor` and portal / EI input | not run: DESK-L1 |
| 8 | ScreenCast `persist_mode = 2` restore tokens | not run: DESK-L1 |

## 8. Measured

Private Xvfb 1920x1080, the DESK-00 GTK 4 fixture app, private D-Bus, a 20-thread laptop shared with other work
(load 3-8 during the runs). Raw records in `eval/results/desk-00/`:

- frozen tasks, both halves, 5 repeats: today's tools
  [`2026-12-20_001818_xvfb_all.jsonl`](../eval/results/desk-00/2026-12-20_001818_xvfb_all.jsonl), the deskd arm
  [`2026-12-20_005305_xvfb_deskd_all.jsonl`](../eval/results/desk-00/2026-12-20_005305_xvfb_deskd_all.jsonl)
  (commit 88612445d);
- what the frozen tasks cannot take (`desktop_deskd_bench.py --stops 100 --micro 200`):
  [`2026-12-20_010138_xvfb_deskd_micro.jsonl`](../eval/results/desk-00/2026-12-20_010138_xvfb_deskd_micro.jsonl)
  (commit 88612445d).

Earlier runs of the same day are kept as they are (`001014` today's tools outside the private mount namespace,
`002233` and `003628` deskd arms, `004526` micro before the last takeover fix).

**Frozen tasks (160 task runs, 10 skipped: the web tasks need a browser).**

| | today (xdotool + mss) | deskd arm |
|---|---|---|
| task runs succeeded | 122 of 160 | 140 of 160 |
| failed | D1, D2 (no drag tool), E3, E4 (newlines lost), E8 (accented capitals typed lower-case), X2 3 of 5 (inputs after the stop) | X1, X2 5 of 5 each (see below) |
| click dispatch p50 / p95 | 103.3 / 104.8 ms | 8.54 / 9.36 ms (8 ms of it is the button hold) |
| key chord p50 / p95 | 15.7 / 28.5 ms | 0.30 / 0.94 ms |
| typing ms per character p50 / p95 | 10.9 / 11.8 | 0.108 / 0.387 |
| drag p50 | none | 151.5 ms (the drag's own 150 ms motion) |
| observation p50 / p95 (grab + PNG) | 42.7 / 78.0 ms | 36.8 / 59.8 ms: grab 4.8 / 7.1, PNG 39.6 / 66.8; unchanged screen 0.28 / 0.44 |
| inputs after a stop / stops with keys held | 130 / 3 | 0 / 0 |
| wait per action, median | 252 ms | 36.8 ms |
| takeovers or dead-man events of the helper | | none in the whole run |

X1 and X2 stop a 2,000-character typing 400 and 800 ms after it starts; the deskd arm types it in about 0.2 s, so
the typing has ended before the stop and the frozen checker reports "inputs after stop = None" (nothing to stop).
The frozen tasks assume slow typing; the stops during typing are measured by the micro bench instead (100 stops,
the typing made long enough). The PNG encoder (take_screenshot's, mss) now dominates the observation: the grab is
no longer the cost.

One earlier deskd arm (`002233`) had two task runs refused as if stopped (S5 typing STOPPED then a key STALE_EPOCH;
S4 a key STALE_EPOCH): not reproduced in the two later deskd arms (320 task runs) nor in the micro benches. Found on
2026-12-21 (below, "The foreign-XTest refusals"): almost certainly the same false takeover, which bumps the epoch
exactly so; that run did not record the helper's events yet, so it cannot be shown for it.

**Study targets (micro bench, 200 samples unless said).**

| Metric | Target | Measured | |
|---|---|---|---|
| click dispatch, hold excluded | ≤ 1 ms p50 (+ 8 ms hold) | 0.187 p50, 0.297 p95; with the 8 ms hold 8.47 | met |
| key chord | ≤ 0.5 ms p50 | 0.132 p50, 0.216 p95 | met |
| typing, verified text | ≤ 0.3 ms/char p50, 100 % equal | 500 plain chars 0.015 ms/char, 20 of 20 exact; 78 mixed (accented capitals, newlines, symbols, doubled letters) 0.046 ms/char, 20 of 20 exact | met |
| raw grab 1080p | ≤ 3 ms p50, ≤ 6 ms p95 | 1.19 p50, 1.42 p95 at the engine (helper alone 1.05 / 1.20); in the frozen tasks' event loop 4.8 / 7.1 | met in isolation; in the bench's loop not met on 12-20, met since DESK-06 (1.59 / 4.85, below) |
| unchanged-screen observation | ≤ 0.3 ms p50 | 0.062 p50, 0.093 p95 | met |
| stop ack, all inputs processed by the server | ≤ 2 ms p50, ≤ 10 ms p99 during typing / drag | typing 0.264 p50, 1.95 p99 (99 of 100 mid-typing); drag 0.354 / 0.603 (100 mid-drag); chord 0.366 / 4.96 | met |
| inputs after the stop / keys held | 0 / 0 in 100 of 100 | key presses the X server processed after the ack: 0 / 0 in each of typing, drag, chord (no partial ack, no fallback, no false takeover) | met |
| takeover -> all released | ≤ 5 ms p50, ≤ 15 ms p95 | the owner on a second master device: 50 of 50 seen, released 0.213 p50, 0.333 p95, 1.57 max (TAKEOVER at the engine 0.249 p50); foreign XTest on our own master: 10 of 10, 0.218 / 0.319 | met |
| helper hung -> released by the engine | ≤ 80 ms, complete | watchdog 67.3 p50, 69.2 max, 10 of 10 complete; hung during a stop: 20.9 p50, 10 of 10 | met |
| helper killed mid-typing -> released, keymap restored | ≤ 40 ms, 10 of 10 | 0.95 p50, 1.20 max, 10 of 10, scratch keycodes restored | met |
| engine killed -> helper releases and exits | (not in the table) | 2.64 p50 (1 ms polling resolution), 10 of 10 | |
| X server killed | engine survives | survived | met |
| helper cold start / RSS | ≤ 20 ms / ≤ 8 MB | 1.72 ms p50, 2.08 max (n = 20; 6.11 p50 since DESK-06's warm-up grab; 6.43-8.39 after the 12-21 start-up fix, §8) / 2.9 MB after the workload; binary 0.6 MB | met |
| cost while desktop_agent is off | 0 processes, 0 imports | start-up module sets identical | met |
| GNOME portal fresh frame | ≤ 40 ms p50 | not measured (Wayland capture is not built; DESK-L1) | not run |

"Inputs after the stop" is counted two ways. The X server's count (the bench's own XI2 listener, every raw press with
a server time after the helper's ack) is the target's metric: 0. The app's count is not: GTK still delivers, after
the ack, the key events the server processed BEFORE it (26,414 over 100 typing stops: the toolkit's backlog of a
typing at 0.015 ms per character), which no release can recall.

**DESK-06, 2026-12-21: the grab in the frozen tasks, and a cheaper picture.** Why 4.8 ms there and 1.19 ms alone: the
frozen bench opens a new session, so a new helper and a new frame ring, for every task, and the X server's first
write into a fresh memfd mapping takes a page fault per 4 KiB page (the first grab of a ring took 3.6-5.3 ms, the
next ones about 1.1 ms); the micro bench reuses one helper and never saw it. `posix_fallocate` only halved it, and
huge pages for shared memory are off on this machine; the helper now makes one discarded grab when it opens the
ring, which moves the cost to the start (cold start 1.72 -> 6.11 ms p50, 6.83 max; target ≤ 20 still met). The
screenshot of a session now goes through the helper and a JPEG (quality 90, no chroma subsampling) instead of mss and
PNG (choice and data: `scripts/bench/desktop_encode_bench.py`,
[`2026-12-21_170435_xvfb_encode.jsonl`](../eval/results/desk-00/2026-12-21_170435_xvfb_encode.jsonl)). Same frozen
tasks, 5 repeats, both halves, before (commit 1ab60eec1, load 6.4)
[`165917`](../eval/results/desk-00/2026-12-21_165917_xvfb_deskd_all.jsonl) and after (commit 24a4f2bec, load 10.5)
[`172210`](../eval/results/desk-00/2026-12-21_172210_xvfb_deskd_all.jsonl); micro after
[`173153`](../eval/results/desk-00/2026-12-21_173153_xvfb_deskd_micro.jsonl) against `010138`:

| | before | after | |
|---|---|---|---|
| raw grab 1080p in the frozen tasks, at the engine, p50 / p95 | 4.26 / 6.69 ms | 1.59 / 4.85 ms (helper alone 1.24 / 4.32) | target ≤ 3 / ≤ 6: now met |
| picture encoding p50 / p95 | PNG 37.2 / 65.2 ms | JPEG 16.1 / 27.7 ms | |
| observation p50 / p95 | 35.9 / 60.7 ms | 12.6 / 25.3 ms | |
| unchanged screen p50 | 0.355 ms | 0.322 ms | |
| wait per action, median | 34.8 ms | 31.1 ms | |
| task runs succeeded | 138 of 160 | 138 of 160 | |
| micro: grab at the engine p50 / p95 | 1.194 / 1.42 ms | 1.415 / 2.106 ms | met, a little slower (load 8.4 against 3-6) |
| micro: unchanged, stop during typing, drag, watchdog | 0.062, 0.248, 0.314, 67.3 ms | 0.064, 0.254, 0.319, 67.4 ms | unchanged |
| micro: RSS / binary | 2,896 KB / 618,432 B | 2,940 KB / 621,728 B | |

Both new arms fail X1 and X2 5 of 5 (as above) and two more task runs each (before T2 twice, after V2 and S3 once):
in all four the helper reported a takeover by a "foreign XTest" device that is its own XTEST keyboard (source 5),
so it released and refused the rest of the task. The 140 of 160 of 2026-12-20 had none of them. Found and fixed the
same day: next paragraph.

**The foreign-XTest refusals, 2026-12-21: found and fixed.** *Cause:* a start-up race. The monitor thread selected
the XI2 raw events itself, after the helper had sent `HELLO`; the engine sends a session's first action (a click)
as soon as `HELLO` arrives. When the machine is busy the monitor thread runs late, the X server processes the click
before the selection, and it never delivers that click's raw events to the monitor (the server delivers a raw event
only to the clients that had selected it when it processed the input; the crate's live test
`an_input_processed_before_the_selection_never_comes_back` shows it). The click's motion and button press stayed at
the front of the echo ledger, so the next press of ours, the typing's first key, was "not the next entry": a foreign
XTest press. That is
why it always struck the first typing after the first click (T2, V2, S3), and only when a fresh helper started under
load. *Evidence:* a temporary trace in a pre-fix build, the three tasks looped 100 times each: 1 false takeover in
300 runs, and the helper's view at that instant
([`174221`](../eval/results/desk-00/2026-12-21_174221_xvfb_deskd_trace_prefix.jsonl)): pending in the ledger the
click's motion and button press, sent 10.5 and 9.5 ms earlier, then `a b c`; received by the monitor since its start,
only the three key presses. *Fix:* `monitor::listen()` selects the events and waits for the server's reply in
`main()` BEFORE `HELLO` (CAP_XI2 is claimed only when it succeeded); the monitor thread starts on that prepared
connection, with the action connection's devices until it has read its own. Nothing in the takeover rule changed
(no time window, no lookahead, the strict-order ledger as in §9). `CARLEGID_DESKD_TRACE` keeps the diagnostic
(§5, off by default). *Tests:* the crate's live tests in a private Xvfb (`cargo test`: 40 fresh helpers whose first
click, typing, chord and scroll go out at once with every CPU busy, no takeover and an empty ledger after each; with
the old order the same test fails 3 runs of 3; and another program's XTest, the owner's key and motion on a second
master pair, a foreign press during our own typing still take over), `tests/tooling/test_desktop_deskd.py` (30
fresh helpers, the trace, another program's XTest), `tests/unit/tools/desktop/test_deskd_client.py` (the trace
file; a re-sweep after `close()` no longer raises in its thread, seen once in the A/B below with the old binary).
*Measured* (the micro bench's new `fresh` section: a fresh helper per run, its first click and typing sent at once,
nothing else on the display, so any takeover is false):

| | before (commit 6fec3af32) | after | |
|---|---|---|---|
| fresh helpers, machine load 9-14 | 3 false takeovers of 300 | 0 of 300; 0 of 100 in the full micro run | [`175924`](../eval/results/desk-00/2026-12-21_175924_xvfb_deskd_fresh_6fec3af32.jsonl), [`175950`](../eval/results/desk-00/2026-12-21_175950_xvfb_deskd_fresh.jsonl), [`181426`](../eval/results/desk-00/2026-12-21_181426_xvfb_deskd_micro.jsonl) |
| fresh helpers, + 20 busy processes (load 14-18) | 22 of 300 (1 action refused) | 0 of 300 | same files |
| frozen tasks, both halves, 5 repeats | 138 of 160, 2 refused by a false takeover (`172210`) | 140 of 160, no helper event; X1, X2 as above (load 12.7) | [`180458`](../eval/results/desk-00/2026-12-21_180458_xvfb_deskd_all.jsonl) |
| frozen: click / chord / typing per char / observation / wait, p50 | 8.62 / 0.365 / 0.029 / 12.4 / 31.1 ms | 8.66 / 0.432 / 0.040 / 12.9 / 32.5 ms | within the bench's noise |
| takeover -> all released, the owner's second master pair, p50 / p95 (12 alternated runs, 300 presses each side) | 0.233 / 0.501 ms | 0.241 / 0.661 ms | [`191219`](../eval/results/desk-00/2026-12-21_191219_xvfb_deskd_takeover_ab.jsonl); target ≤ 5 / ≤ 15 |
| another program's XTest on our own master: seen / released p50 | 59 of 60 / 0.236 ms | 57 of 60 / 0.233 ms | same file; the misses: below |
| stop ack p50 during typing / drag / chord, two alternated pairs | 0.346, 0.306 / 0.393, 0.392 / 0.422, 0.374 ms | 0.308, 0.263 / 0.410, 0.394 / 0.438, 0.353 ms | `181559`, `182502`, `185454`, `190324` (`_ab_<commit>`); inputs after the ack 0, keys held 0 in all |
| helper cold start p50 (n = 20), same pairs | 9.64, 8.33 ms | 8.39, 6.43 ms | `listen()` now runs before HELLO: no slower |
| binary / RSS after the workload | 621,728 B / 2,932-2,936 KB | 626,960 B / 2,880-2,972 KB | +5 KB: `listen()` and the trace |

The frozen run's binary was built from commit 273bfb317 (its header says 6a969d49e, the commit read when the run
ended; the only difference is the trace line written after the release instead of before, and the trace was off).
The A/B pairs alternate the old and the new binary on the same rig (`desktop_deskd_bench.py --helper`), raw records
`2026-12-21_*_xvfb_deskd_ab_<commit>.jsonl`; a second old run crashed in its stops when the engine's watchdog killed
the helper under load 22 (the bench does not survive a killed helper; not related to this change) and was run
again.

*Still open, not caused by this change:* in the takeover A/B, 4 presses of another program on our own master were not
seen (1 with the old binary, 3 with the new; none in the 70 other such presses of the day's runs). The rig presses
Shift_L while our 2,000-character typing runs, and the typing presses Shift for each of its 17 capitals: a modifier
pressed while it is already down on the device makes no event at all (the X server drops it; live test
`a_modifier_pressed_while_it_is_down_makes_no_raw_event`, while a plain key comes back repeat-flagged), and when the
other program's press comes just before ours it takes our ledger entry and our own press then makes none. The owner's
own devices are never affected (600 of 600 seen in the A/B). Closing it needs the releases in the ledger too (the
other program's release of a modifier we hold does come back), which touches every release path, the emergency
connection's included: §11.

**How this differs from the other agent's figures.** Their numbers (study §6) are their own claims on their own
hardware, mostly a live X11 or a nested GNOME session; ours are a private Xvfb on this laptop, under load, with the
scripted DESK-00 tasks and no model. Different machine, display server and method: nothing here says carlegid-deskd
is faster than they are. A same-machine run of both (DESK-BENCH) is still to do. The study also planned a pure-Python
Xlib arm and a final-split-only run under the DESK-BENCH rules: neither is done; both halves were run here, as asked.

## 9. Where it differs from the study

- **No autorepeat change.** The study planned to switch off `RepeatKeys` on the XTEST keyboard only; §7.2 shows the
  XTEST slave's own control does not govern its repeat (the master's does, and that is the owner's too), so the
  helper never touches autorepeat. No key of ours stays down long enough to repeat: one flush per character, a held
  chord ends with STOP, a takeover, the dead-man rule or the engine's release.
- **Releases in one round trip**, blind for every key and button the helper ever pressed, instead of reading the
  devices' state first (two more round trips); the state is read only in the delayed sweeps of a partial stop.
- **Strict-order echo ledger** of presses and motions only (no time window, no lookahead): a foreign press identical
  to our next one takes its entry, and then our own echo no longer matches, so the takeover is seen one event later,
  never missed. Releases are not recorded (they take nothing over, and the emergency connection's order is not ours).
- **16 scratch keycodes** instead of 8; **a round trip every 8 characters** (the stop's release waits for the
  server's backlog, measured: ack p50 2.95 to 1.33 ms under load going from 32 to 8 with the one-round-trip release).
- **Parent polling** (50 ms) instead of `PR_SET_PDEATHSIG`: a signal would kill the helper without releasing.
- Tried and dropped: raising the helper's X client priority (SYNC `SetPriority`): no measurable difference in stop
  latency over 3 alternated runs of 40 stops each on a loaded machine.

## 10. Failure modes

| What happens | What releases | Measured |
|---|---|---|
| a stop during an action | the helper, before `STOP_ACK` | §8 |
| the owner takes over | the helper's monitor thread, before `TAKEOVER` | §8 |
| the helper hangs (SIGSTOP) | the engine: watchdog or stop timeout, SIGKILL, own X connection | §8 |
| the helper dies (SIGKILL) | the engine at end of file on `ctl`, own X connection | §8 |
| the engine dies | the helper (parent changed), then it exits | §8 |
| the X server dies | nothing is held any more; the engine survives (its Xlib handlers never exit) | §8 |
| the engine stops pinging while a key is held | the helper after 300 ms (`DEADMAN`) | unit-checked |

## 11. Not done yet

- **Wayland-native windows**: capture through the ScreenCast portal and PipeWire is built in the engine (DESK-06,
  §12: dbus_fast and the system's GStreamer, no new crate) but NOT verified live (DESK-L1); input through the
  RemoteDesktop portal / libei: a later step (extra crates, the owner's OK first).
- **GNOME live checks** (DESK-L1, on the owner's session, with his OK): §7 items 1, 7 and 8.
- per-app pacing notes (Qt, Chromium/Electron: no such app
  runs in the private display yet, so the doubled-letter gap and the settle time are measured for GTK 4 only);
  typing under other layouts (`setxkbmap it`, a second group active).
- A same-machine comparison with the other agent (DESK-BENCH): until then no claim against it.
- Another program's XTest press of a modifier the helper holds (or is about to press) on its own master is not seen
  (§8, the foreign-XTest paragraph: 4 of 120 in the A/B); releases in the echo ledger would close it.

## 12. Continuous capture (DESK-06)

`engine/tools/desktop/capture_stream.py`, behind `desktop_agent.capture_stream` (off by default; also needs
`desktop_agent.enabled`). What the desktop agent sees while a session runs, and nothing else:

- **Session-bound.** A stream belongs to one desktop session (DESK-02) and one scope the owner chose: a window (its X11
  id, and its pid when known), a region, or a monitor. Every frame checks that the session is alive and not stopped;
  the session's end and the priority stop (DESK-03) end the stream; a takeover of the helper pauses it.
- **Private (DESK-PRIV).** Every frame goes through `privacy.PrivateCapture`: the scope is located again, an excluded
  program (or one covering the window) refuses the frame, only the scope's rectangle is grabbed, and the secret fields
  of every accessible window overlapping it (password, PIN, one-time code, card: AT-SPI roles and labels) are black
  in every frame, in image pixels for a HiDPI stream too. A secret field that cannot be placed means no frame. Without
  an accessibility reader nothing is known, so nothing is masked: the frame is still the scope only.
- **Change-gated, adaptive, bounded.** A frame only when something changed inside the scope (the helper's DAMAGE:
  `UNCHANGED` costs one round trip; PipeWire's damage-driven frames; a pixel comparison for the mss fallback), with
  its dirty rectangle; `capture_fps_active` (8) for 3 s after a session step or a `poke()` (the agent acts, the owner
  talks), `capture_fps_idle` (1) otherwise; a ring of `capture_ring` (3) frames; a frame older than
  `capture_max_age_s` (2 s) or from an older layout is stale: `latest()` never returns it and `to_screen()` refuses
  its coordinates.
- **Stamped.** Each frame: its observation version (`observation()` gives the session's `Observation`), monotonic
  and wall time, the layout generation, its box on the screen and its scale (image pixels per screen unit).
- **Layout.** A new layout (screen size, monitors, their size in mm or scale) drops every older frame. A monitor is
  followed by its RandR name: unplugged, the capture ends (it never moves to the monitor that takes its index); a
  region is clipped to the screen, never extended; a window that disappears ends its capture. Negative positions (a
  monitor left of the primary, as a portal reports it) are kept as they are.

**Backends.** `deskd` (X11 / XWayland: the session's helper, region capture, its own layout generation), `x11` (mss,
else ImageMagick's `import`), `portal` (GNOME Wayland: `screen_portal.py`), `browser` (frames pushed by the web
interface's screen sharing; their coordinates are the shared surface's, so they are never used for a click).

**GNOME Wayland portal: NOT VERIFIED LIVE.** `screen_portal.py` runs the ScreenCast flow on the session bus with
dbus_fast (CreateSession, SelectSources: one monitor or one window, the cursor drawn in, `persist_mode` 0, then
Start, which shows GNOME's own dialog: one dialog per stream, and a stream lives as long as its desktop session;
declined = no frame), OpenPipeWireRemote, and `portal_frames.py`, run by the system's Python with GStreamer's
`pipewiresrc`, keeps only the newest frame. Checked here only on a fake bus and on a GStreamer test pattern; no portal
was opened and no real screen captured. DESK-L1 checks it on the owner's session. The web interface does not push
frames to a stream yet: the `browser` backend is the engine's side only.

**take_screenshot.** With `desktop_agent.screenshot_helper` on and a session on this display, `take_screenshot`
grabs the whole screen through the helper and saves a JPEG (`screenshot_format`: `jpeg`, quality 90 with no chroma
subsampling, or `png_fast`, lossless at zlib level 1). The picture keeps the screen's size, so the model's pixel
coordinates stay the screen's; no tool schema changes. Any other case keeps mss and its PNG.
