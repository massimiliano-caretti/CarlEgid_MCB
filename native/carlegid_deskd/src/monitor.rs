//! The takeover monitor: XI 2.1 raw events of every master device on its own connection.
//!
//! Two rules instead of a device-name suffix: (1) only the XTEST slaves of the master pair the helper injects
//! through are candidates for "ours" (every other device, other XTEST devices included, is foreign); (2) an event
//! of those slaves must match the echo ledger (ledger.rs), else it is foreign injection (xdotool, x11vnc, another
//! agent). Foreign activity (a key press, a button press, a scroll, motion beyond a 6 px deadband) is a takeover:
//! THIS thread bumps the epoch, releases everything (the same routine as STOP) and only then tells the engine.
//! It reports THAT a key was pressed, never which one (Escape excepted): no keylogging.
//! RandR screen changes bump the layout generation (coordinate actions on an older observation are refused).
//!
//! The raw events are selected by `listen()`, which main() calls BEFORE it sends HELLO: the server delivers raw
//! events only to clients that had selected them when it processed the input, so an action processed before the
//! selection would leave its entries in the ledger with no echo ever coming, and the next press of ours would look
//! foreign (the "foreign XTest" refusals of the 2026-12-21 frozen runs: docs/DESKD.md §8).
//!
//! With CARLEGID_DESKD_TRACE set, a foreign-XTest takeover also writes one JSON line to stderr: the event, the
//! ledger's pending entries and the last raw events seen, after the release (a diagnostic, off by default; key codes
//! only of the helper's own XTEST devices, never of the owner's).

use std::collections::HashMap;
use std::sync::atomic::Ordering;
use std::sync::Arc;

use x11rb::connection::Connection;
use x11rb::protocol::randr::{self, ConnectionExt as _};
use x11rb::protocol::xinput::{self, ConnectionExt as _};
use x11rb::protocol::Event;
use x11rb::rust_connection::RustConnection;

use crate::ledger::Kind;
use crate::proto;
use crate::state::now_ns;
use crate::x::{discover_devices, read_keymap, Devices, XResult};
use crate::Helper;

const DEADBAND_PX: f64 = 6.0;
const DEADBAND_WINDOW_NS: u64 = 250_000_000;

const TRACE_DEPTH: usize = 32;

/// One raw event as the monitor saw it (for the trace only).
#[derive(Debug, Clone, Copy, Default)]
struct Seen {
    what: u8, // b'k' key press, b'b' button press, b'm' motion
    source: u16,
    detail: u32,
    flags: u32,
    time: u32,
    at_ns: u64,
}

struct Monitor {
    helper: Arc<Helper>,
    conn: RustConnection,
    devices: Devices,
    absolute: HashMap<u16, bool>,
    escape: u8,
    motion_sum: f64,
    motion_since: u64,
    trace: bool,
    seen: [Seen; TRACE_DEPTH],
    seen_next: usize,
}

/// Selects the raw events (and hierarchy and RandR changes) on the monitor's connection and returns once the server
/// has processed the selection. main() calls it before HELLO, so before any action of ours can reach the server:
/// every event of ours has its echo. Err: no XI 2.2 here, and HELLO does not claim CAP_XI2.
pub fn listen(conn: &RustConnection, root: u32) -> XResult<()> {
    conn.xinput_xi_query_version(2, 2)?.reply()?;
    // presses and motions only: a release takes nothing over and is not in the echo ledger
    let raw = xinput::XIEventMask::RAW_KEY_PRESS | xinput::XIEventMask::RAW_BUTTON_PRESS
        | xinput::XIEventMask::RAW_MOTION;
    conn.xinput_xi_select_events(root, &[
        xinput::EventMask { deviceid: 1, mask: vec![raw] },                            // every master
        xinput::EventMask { deviceid: 0, mask: vec![xinput::XIEventMask::HIERARCHY] }, // every device
    ])?;
    if conn.randr_query_version(1, 5).ok().and_then(|c| c.reply().ok()).is_some() {
        conn.randr_select_input(root, randr::NotifyMask::SCREEN_CHANGE)?;
    }
    crate::x::sync(conn)
}

/// The monitor thread's body, on a connection `listen()` prepared: the events that arrived in the meantime wait in
/// the connection and are judged once the devices are known.
pub fn monitor_loop(helper: Arc<Helper>, conn: RustConnection) {
    let escape = read_keymap(&conn).ok().and_then(|m| m.keycode_of(crate::keymap::XK_ESCAPE)).unwrap_or(9);
    let devices = helper.devices; // the action connection's own: right even if the first re-read fails
    let mut monitor = Monitor { helper, conn, devices, absolute: HashMap::new(), escape, motion_sum: 0.0,
                                motion_since: 0, trace: std::env::var_os("CARLEGID_DESKD_TRACE").is_some_and(|v| !v.is_empty()),
                                seen: [Seen::default(); TRACE_DEPTH], seen_next: 0 };
    monitor.read_devices();
    loop {
        let Ok(event) = monitor.conn.wait_for_event() else { return };
        monitor.handle(event);
    }
}

impl Monitor {
    fn read_devices(&mut self) {
        if let Ok((devices, all)) = discover_devices(&self.conn) {
            self.devices = devices;
            self.absolute = all
                .iter()
                .map(|device| {
                    let absolute = device.classes.iter().any(|class| {
                        matches!(&class.data, xinput::DeviceClassData::Valuator(v) if v.mode == xinput::ValuatorMode::ABSOLUTE)
                    });
                    (device.deviceid, absolute)
                })
                .collect();
        }
    }

    fn ours(&self, source: u16) -> bool {
        source != 0 && (source == self.devices.xtest_keyboard || source == self.devices.xtest_pointer)
    }

    fn remember(&mut self, what: u8, source: u16, detail: u32, flags: u32, time: u32) {
        let detail = if self.ours(source) { detail } else { 0 }; // never the owner's keys
        self.seen[self.seen_next % TRACE_DEPTH] = Seen { what, source, detail, flags, time, at_ns: now_ns() };
        self.seen_next = self.seen_next.wrapping_add(1);
    }

    fn handle(&mut self, event: Event) {
        if self.trace {
            match &event {
                Event::XinputRawKeyPress(e) => self.remember(b'k', e.sourceid, e.detail, u32::from(e.flags), e.time),
                Event::XinputRawButtonPress(e) => self.remember(b'b', e.sourceid, e.detail, u32::from(e.flags), e.time),
                Event::XinputRawMotion(e) => self.remember(b'm', e.sourceid, 0, u32::from(e.flags), e.time),
                _ => {}
            }
        }
        match event {
            Event::XinputRawKeyPress(e) => {
                if u32::from(e.flags) & u32::from(xinput::KeyEventFlags::KEY_REPEAT) != 0
                    && (!self.ours(e.sourceid) || self.helper.shared.chord_held.load(Ordering::Acquire))
                {
                    // the server's autorepeat of a key already counted; from our own device it can only be
                    // autorepeat while we hold a chord: otherwise it is a foreign press of a key we hold
                    return;
                }
                let kind = if e.detail as u8 == self.escape { proto::TK_ESCAPE } else { proto::TK_KEY };
                self.classify(e.sourceid, Kind::KeyPress, e.detail, None, kind, e.time);
            }
            Event::XinputRawButtonPress(e) => {
                self.classify(e.sourceid, Kind::ButtonPress, e.detail, None, proto::TK_BUTTON, e.time)
            }
            Event::XinputRawMotion(e) => {
                let values: Vec<f64> = e.axisvalues.iter().map(|v| v.integral as f64 + v.frac as f64 / 4294967296.0).collect();
                let mask = e.valuator_mask.first().copied().unwrap_or(0);
                let position = (mask & 3 == 3 && values.len() >= 2).then(|| (values[0].round() as i32, values[1].round() as i32));
                if self.ours(e.sourceid) {
                    self.classify(e.sourceid, Kind::Motion, 0, position, proto::TK_MOTION, e.time);
                    return;
                }
                let absolute = self.absolute.get(&e.sourceid).copied().unwrap_or(false);
                let raw: Vec<f64> = e.axisvalues_raw.iter().map(|v| v.integral as f64 + v.frac as f64 / 4294967296.0).collect();
                let now = now_ns();
                if now.saturating_sub(self.motion_since) > DEADBAND_WINDOW_NS {
                    self.motion_sum = 0.0;
                    self.motion_since = now;
                }
                self.motion_sum += raw.iter().take(2).map(|v| v.abs()).sum::<f64>();
                if absolute || self.motion_sum > DEADBAND_PX {
                    self.motion_sum = 0.0;
                    self.takeover(proto::TK_MOTION, e.sourceid, e.time);
                }
            }
            Event::XinputHierarchy(_) => self.read_devices(),
            Event::RandrScreenChangeNotify(_) => {
                self.helper.shared.layout_gen.fetch_add(1, Ordering::AcqRel);
            }
            _ => {}
        }
    }

    fn classify(&mut self, source: u16, kind: Kind, detail: u32, position: Option<(i32, i32)>, takeover: u8, time: u32) {
        if self.ours(source) {
            let matched = self.helper.ledger.lock().map(|mut l| l.matches(kind, detail, position, now_ns())).unwrap_or(true);
            if matched {
                return;
            }
            self.takeover(proto::TK_FOREIGN_XTEST, source, time);
            if self.trace {
                self.write_trace(source, kind, detail, time); // after the release: the trace never delays it
            }
            return;
        }
        self.takeover(takeover, source, time);
    }

    fn write_trace(&self, source: u16, kind: Kind, detail: u32, time: u32) {
        let now = now_ns();
        let pending = self.helper.ledger.lock().map(|l| l.describe(now)).unwrap_or_default();
        let count = self.seen_next.min(TRACE_DEPTH);
        let raw: Vec<String> = (0..count)
            .map(|i| self.seen[(self.seen_next + TRACE_DEPTH - count + i) % TRACE_DEPTH])
            .map(|s| format!("[\"{}\",{},{},{},{},{}]", s.what as char, s.source, s.detail, s.flags, s.time,
                             now.saturating_sub(s.at_ns) / 1000))
            .collect();
        eprintln!("{{\"trace\":\"foreign_xtest\",\"source\":{source},\"kind\":\"{kind:?}\",\"detail\":{detail},\
                   \"time\":{time},\"chord\":{},\"pending\":[{pending}],\"raw_us_ago\":[{}]}}",
                  self.helper.shared.chord_held.load(Ordering::Acquire), raw.join(","));
    }

    /// Release first, then report: never waits for the engine, the session or the model.
    fn takeover(&mut self, kind: u8, source: u16, server_time: u32) {
        let seen_ns = now_ns();
        if self.helper.shared.paused.swap(true, Ordering::AcqRel) {
            return; // already paused: nothing of ours runs, nothing to release again
        }
        self.helper.shared.stats_takeovers.fetch_add(1, Ordering::Relaxed);
        let released = crate::stop_and_release(&self.helper);
        let message = proto::Writer::new(proto::TAKEOVER, 0, released.epoch)
            .u8(kind)
            .u8(released.partial as u8)
            .u16(source)
            .u64(seen_ns)
            .u64(released.done_ns)
            .u32(server_time)
            .u16(released.count as u16)
            .buf;
        let _ = rustix::net::send(&self.helper.ctl, &message, rustix::net::SendFlags::NOSIGNAL);
    }
}
