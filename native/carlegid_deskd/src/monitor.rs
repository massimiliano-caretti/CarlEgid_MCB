//! The takeover monitor: XI 2.1 raw events of every master device on its own connection.
//!
//! Two rules instead of a device-name suffix: (1) only the XTEST slaves of the master pair the helper injects
//! through are candidates for "ours" (every other device, other XTEST devices included, is foreign); (2) an event
//! of those slaves must match the echo ledger (ledger.rs), else it is foreign injection (xdotool, x11vnc, another
//! agent). Foreign activity (a key press, a button press, a scroll, motion beyond a 6 px deadband) is a takeover:
//! THIS thread bumps the epoch, releases everything (the same routine as STOP) and only then tells the engine.
//! It reports THAT a key was pressed, never which one (Escape excepted): no keylogging.
//! RandR screen changes bump the layout generation (coordinate actions on an older observation are refused).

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
use crate::x::{discover_devices, read_keymap, Devices};
use crate::Helper;

const DEADBAND_PX: f64 = 6.0;
const DEADBAND_WINDOW_NS: u64 = 250_000_000;

struct Monitor {
    helper: Arc<Helper>,
    conn: RustConnection,
    devices: Devices,
    absolute: HashMap<u16, bool>,
    escape: u8,
    motion_sum: f64,
    motion_since: u64,
}

pub fn monitor_loop(helper: Arc<Helper>, conn: RustConnection, root: u32) {
    let ready = (|| -> crate::x::XResult<()> {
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
        crate::x::sync(&conn)
    })();
    if ready.is_err() {
        return; // no XI2 here: HELLO did not claim the capability, the engine knows
    }
    let escape = read_keymap(&conn).ok().and_then(|m| m.keycode_of(crate::keymap::XK_ESCAPE)).unwrap_or(9);
    let mut monitor = Monitor { helper, conn, devices: Devices::default(), absolute: HashMap::new(), escape,
                                motion_sum: 0.0, motion_since: 0 };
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

    fn handle(&mut self, event: Event) {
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
            return;
        }
        self.takeover(takeover, source, time);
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
