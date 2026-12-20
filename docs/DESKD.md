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
  (`DISPLAY`, `XAUTHORITY`, `LANG`, `LC_ALL`, `XDG_RUNTIME_DIR`).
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

**Capture.** MIT-SHM `AttachFd` on the engine's frame memfd: the X server writes the screen straight into a 3-slot
ring the engine reads without a copy (BGRX). DAMAGE on the root (bounding box) tells whether anything changed since
the last frame: if not, the answer is `UNCHANGED` after one round trip, and nothing is grabbed. RandR screen changes
bump a layout generation; an action can carry the generation of its observation and is refused when it is stale.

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

The watchdog declares the helper hung when a PONG is 50 ms late with nothing pending on the socket; `stop()`
declares it hung when its `STOP_ACK` is 20 ms late. Either way the engine SIGKILLs it (so it can send nothing more)
and releases on its own X connection: held inputs, the touched keys still down, the touched buttons, the scratch
keycodes, then `XSync`, repeated at +20 and +60 ms. That connection chains its own Xlib error handlers and requires
`XSetIOErrorExitHandler` (libX11 1.7+): a broken display never ends the engine.

Once a session uses the helper it never silently falls back: a takeover pauses it, a helper that hung or died ends
with an error for the action. `take_screenshot` is not wired to the helper yet (the bench's deskd arm uses the
helper's capture directly).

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
S4 a key STALE_EPOCH): not reproduced in the two later deskd arms (320 task runs) nor in the micro benches, cause not found (a takeover or
the dead-man rule are the suspects; the arm now records the helper's own events per task, and the later runs have
none). Open.

**Study targets (micro bench, 200 samples unless said).**

| Metric | Target | Measured | |
|---|---|---|---|
| click dispatch, hold excluded | ≤ 1 ms p50 (+ 8 ms hold) | 0.187 p50, 0.297 p95; with the 8 ms hold 8.47 | met |
| key chord | ≤ 0.5 ms p50 | 0.132 p50, 0.216 p95 | met |
| typing, verified text | ≤ 0.3 ms/char p50, 100 % equal | 500 plain chars 0.015 ms/char, 20 of 20 exact; 78 mixed (accented capitals, newlines, symbols, doubled letters) 0.046 ms/char, 20 of 20 exact | met |
| raw grab 1080p | ≤ 3 ms p50, ≤ 6 ms p95 | 1.19 p50, 1.42 p95 at the engine (helper alone 1.05 / 1.20); in the frozen tasks' event loop 4.8 / 7.1 | met in isolation; not met inside the bench's loaded event loop |
| unchanged-screen observation | ≤ 0.3 ms p50 | 0.062 p50, 0.093 p95 | met |
| stop ack, all inputs processed by the server | ≤ 2 ms p50, ≤ 10 ms p99 during typing / drag | typing 0.264 p50, 1.95 p99 (99 of 100 mid-typing); drag 0.354 / 0.603 (100 mid-drag); chord 0.366 / 4.96 | met |
| inputs after the stop / keys held | 0 / 0 in 100 of 100 | key presses the X server processed after the ack: 0 / 0 in each of typing, drag, chord (no partial ack, no fallback, no false takeover) | met |
| takeover -> all released | ≤ 5 ms p50, ≤ 15 ms p95 | the owner on a second master device: 50 of 50 seen, released 0.213 p50, 0.333 p95, 1.57 max (TAKEOVER at the engine 0.249 p50); foreign XTest on our own master: 10 of 10, 0.218 / 0.319 | met |
| helper hung -> released by the engine | ≤ 80 ms, complete | watchdog 67.3 p50, 69.2 max, 10 of 10 complete; hung during a stop: 20.9 p50, 10 of 10 | met |
| helper killed mid-typing -> released, keymap restored | ≤ 40 ms, 10 of 10 | 0.95 p50, 1.20 max, 10 of 10, scratch keycodes restored | met |
| engine killed -> helper releases and exits | (not in the table) | 2.64 p50 (1 ms polling resolution), 10 of 10 | |
| X server killed | engine survives | survived | met |
| helper cold start / RSS | ≤ 20 ms / ≤ 8 MB | 1.72 ms p50, 2.08 max (n = 20) / 2.9 MB after the workload; binary 0.6 MB | met |
| cost while desktop_agent is off | 0 processes, 0 imports | start-up module sets identical | met |
| GNOME portal fresh frame | ≤ 40 ms p50 | not measured (Wayland capture is not built; DESK-L1) | not run |

"Inputs after the stop" is counted two ways. The X server's count (the bench's own XI2 listener, every raw press with
a server time after the helper's ack) is the target's metric: 0. The app's count is not: GTK still delivers, after
the ack, the key events the server processed BEFORE it (26,414 over 100 typing stops: the toolkit's backlog of a
typing at 0.015 ms per character), which no release can recall.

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

- **Wayland-native windows**: capture through the ScreenCast portal and PipeWire (raw frames in the helper), input
  through the RemoteDesktop portal / libei: a later step (extra crates, the owner's OK first).
- **GNOME live checks** (DESK-L1, on the owner's session, with his OK): §7 items 1, 7 and 8.
- `take_screenshot` through the helper; per-window capture; per-app pacing notes (Qt, Chromium/Electron: no such app
  runs in the private display yet, so the doubled-letter gap and the settle time are measured for GTK 4 only);
  typing under other layouts (`setxkbmap it`, a second group active).
- A same-machine comparison with the other agent (DESK-BENCH): until then no claim against it.
