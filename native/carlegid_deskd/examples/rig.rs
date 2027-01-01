//! The measuring rig of the deskd bench (scripts/bench/desktop_deskd_bench.py), never shipped: it plays "the
//! owner" and "another program" inside the bench's PRIVATE Xvfb only, and observes the server.
//!
//! One command per stdin line, one JSON line per answer on stdout:
//!   devices | add-master NAME (a second master pair; this client's core events then go through ITS XTEST
//!   slaves: "the owner's" hand, which the helper must call foreign) | key KC | press KC | release KC
//!   | button B | motion X Y | listen (start counting raw events) | counts (per source and kind since listen)
//!   | repeat DEV on|off | repeat-get DEV | state DEV (keys down) | keysym KC | sleep MS
//! Times are CLOCK_MONOTONIC ns ("flushed": the request left this process; "synced": the server processed it).

use std::collections::BTreeMap;
use std::io::BufRead;

use x11rb::connection::Connection;
use x11rb::protocol::xinput::{self, ConnectionExt as _};
use x11rb::protocol::xkb::{self, ConnectionExt as _};
use x11rb::protocol::xproto::{self, ConnectionExt as _};
use x11rb::wrapper::ConnectionExt as _;
use x11rb::protocol::xtest::ConnectionExt as _;
use x11rb::protocol::Event;
use x11rb::rust_connection::RustConnection;

fn now_ns() -> u64 {
    let ts = rustix::time::clock_gettime(rustix::time::ClockId::Monotonic);
    ts.tv_sec as u64 * 1_000_000_000 + ts.tv_nsec as u64
}

fn sync(conn: &RustConnection) {
    conn.get_input_focus().unwrap().reply().unwrap();
}

fn fake(conn: &RustConnection, root: u32, kind: u8, detail: u8, x: i16, y: i16) -> (u64, u64) {
    conn.xtest_fake_input(kind, detail, 0, if kind == 6 { root } else { 0 }, x, y, 0).unwrap();
    conn.flush().unwrap();
    let flushed = now_ns();
    sync(conn);
    (flushed, now_ns())
}

fn repeat(conn: &RustConnection, device: u16, on: bool) {
    let zero = [0u8; 32];
    conn.xkb_set_controls(device, 0u8.into(), 0u8.into(), 0u8.into(), 0u8.into(), 0u16.into(), 0u16.into(),
        0u16.into(), 0u16.into(), 0, 0, 0u16.into(), xkb::BoolCtrl::REPEAT_KEYS,
        if on { xkb::BoolCtrl::REPEAT_KEYS } else { 0u32.into() }, xkb::Control::CONTROLS_ENABLED,
        0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0u32.into(), 0u32.into(), 0u16.into(), 0u16.into(), &zero).unwrap();
    sync(conn);
}

fn main() {
    let (conn, screen) = x11rb::connect(None).expect("X");
    let root = conn.setup().roots[screen].root;
    conn.xinput_xi_query_version(2, 2).unwrap().reply().unwrap();
    conn.xkb_use_extension(1, 0).unwrap().reply().unwrap();
    let mut counts: BTreeMap<String, u32> = BTreeMap::new();
    let mut listening = false;
    let mut marker: u32 = 0;
    let mut pending: Vec<(&str, u16, u32, bool)> = Vec::new();
    let stdin = std::io::stdin();
    for line in stdin.lock().lines() {
        let Ok(line) = line else { break };
        let parts: Vec<&str> = line.split_whitespace().collect();
        if parts.is_empty() {
            continue;
        }
        let num = |i: usize| parts.get(i).and_then(|v| v.parse::<i64>().ok()).unwrap_or(0);
        if listening && parts[0] == "counts" {
            while let Ok(Some(event)) = conn.poll_for_event() {
                let (name, source, repeat_flag) = match event {
                    Event::XinputRawKeyPress(e) => ("key_press", e.sourceid, u32::from(e.flags) & (1 << 16) != 0),
                    Event::XinputRawKeyRelease(e) => ("key_release", e.sourceid, false),
                    Event::XinputRawButtonPress(e) => ("button_press", e.sourceid, false),
                    Event::XinputRawButtonRelease(e) => ("button_release", e.sourceid, false),
                    Event::XinputRawMotion(e) => ("motion", e.sourceid, false),
                    _ => continue,
                };
                let key = format!("{source}:{name}{}", if repeat_flag { ":repeat" } else { "" });
                *counts.entry(key).or_default() += 1;
            }
        }
        let answer = match parts[0] {
            "devices" => {
                let infos = conn.xinput_xi_query_device(0u16).unwrap().reply().unwrap().infos;
                let items: Vec<String> = infos.iter().map(|d| format!("{{\"id\":{},\"name\":{:?},\"type\":{},\"attachment\":{}}}",
                    d.deviceid, String::from_utf8_lossy(&d.name), u16::from(d.type_), d.attachment)).collect();
                format!("{{\"devices\":[{}]}}", items.join(","))
            }
            "add-master" => {
                let name = parts.get(1).copied().unwrap_or("owner").as_bytes().to_vec();
                let len = ((8 + (name.len() + 3) / 4 * 4) / 4) as u16;
                let change = xinput::HierarchyChange { len, data: xinput::HierarchyChangeData::AddMaster(
                    xinput::HierarchyChangeDataAddMaster { send_core: true, enable: true, name: name.clone() }) };
                conn.xinput_xi_change_hierarchy(&[change]).unwrap();
                sync(&conn);
                let infos = conn.xinput_xi_query_device(0u16).unwrap().reply().unwrap().infos;
                let wanted = format!("{} pointer", String::from_utf8_lossy(&name));
                let master = infos.iter().find(|d| String::from_utf8_lossy(&d.name) == wanted).map(|d| d.deviceid).unwrap();
                conn.xinput_xi_set_client_pointer(x11rb::NONE, master).unwrap();
                sync(&conn);
                let slaves: Vec<String> = infos.iter().filter(|d| {
                    let name = String::from_utf8_lossy(&d.name);
                    name.starts_with(&String::from_utf8_lossy(&parts.get(1).copied().unwrap_or("owner").as_bytes().to_vec()).to_string()) && name.contains("XTEST")
                }).map(|d| d.deviceid.to_string()).collect();
                format!("{{\"master_pointer\":{master},\"xtest\":[{}]}}", slaves.join(","))
            }
            "key" => {
                let (flushed, _) = fake(&conn, root, 2, num(1) as u8, 0, 0);
                let (_, synced) = fake(&conn, root, 3, num(1) as u8, 0, 0);
                format!("{{\"flushed\":{flushed},\"synced\":{synced}}}")
            }
            "press" | "release" => {
                let kind = if parts[0] == "press" { 2 } else { 3 };
                let (flushed, synced) = fake(&conn, root, kind, num(1) as u8, 0, 0);
                format!("{{\"flushed\":{flushed},\"synced\":{synced}}}")
            }
            "button" => {
                let (flushed, _) = fake(&conn, root, 4, num(1) as u8, 0, 0);
                let (_, synced) = fake(&conn, root, 5, num(1) as u8, 0, 0);
                format!("{{\"flushed\":{flushed},\"synced\":{synced}}}")
            }
            "button-release" => {
                let (flushed, synced) = fake(&conn, root, 5, num(1) as u8, 0, 0);
                format!("{{\"flushed\":{flushed},\"synced\":{synced}}}")
            }
            "motion" => {
                let (flushed, synced) = fake(&conn, root, 6, 0, num(1) as i16, num(2) as i16);
                format!("{{\"flushed\":{flushed},\"synced\":{synced}}}")
            }
            "listen" => {
                let mask = xinput::XIEventMask::RAW_KEY_PRESS | xinput::XIEventMask::RAW_KEY_RELEASE
                    | xinput::XIEventMask::RAW_BUTTON_PRESS | xinput::XIEventMask::RAW_BUTTON_RELEASE
                    | xinput::XIEventMask::RAW_MOTION;
                conn.xinput_xi_select_events(root, &[xinput::EventMask { deviceid: 0, mask: vec![mask] }]).unwrap();
                sync(&conn);
                listening = true;
                counts.clear();
                "{\"listening\":true}".to_string()
            }
            "counts" => {
                sync(&conn);
                while let Ok(Some(event)) = conn.poll_for_event() {
                    let (name, source, repeat_flag) = match event {
                        Event::XinputRawKeyPress(e) => ("key_press", e.sourceid, u32::from(e.flags) & (1 << 16) != 0),
                        Event::XinputRawKeyRelease(e) => ("key_release", e.sourceid, false),
                        Event::XinputRawButtonPress(e) => ("button_press", e.sourceid, false),
                        Event::XinputRawButtonRelease(e) => ("button_release", e.sourceid, false),
                        Event::XinputRawMotion(e) => ("motion", e.sourceid, false),
                        _ => continue,
                    };
                    let key = format!("{source}:{name}{}", if repeat_flag { ":repeat" } else { "" });
                    *counts.entry(key).or_default() += 1;
                }
                let items: Vec<String> = counts.iter().map(|(k, v)| format!("{k:?}:{v}")).collect();
                counts.clear();
                format!("{{\"counts\":{{{}}}}}", items.join(","))
            }
            "repeat" => {
                repeat(&conn, num(1) as u16, parts.get(2) == Some(&"on"));
                "{\"ok\":true}".to_string()
            }
            "repeat-get" => {
                let reply = conn.xkb_get_controls(num(1) as u16).unwrap().reply().unwrap();
                let on = u32::from(reply.enabled_controls) & 1 != 0;
                format!("{{\"repeat\":{on},\"delay\":{},\"interval\":{}}}", reply.repeat_delay, reply.repeat_interval)
            }
            "state" => {
                let reply = conn.xinput_query_device_state(num(1) as u8).unwrap().reply().unwrap();
                let mut down = Vec::new();
                for class in reply.classes {
                    match class.data {
                        xinput::InputStateData::Key(k) => {
                            for code in 8u16..256 {
                                if k.keys[(code / 8) as usize] & (1 << (code % 8)) != 0 {
                                    down.push(format!("\"k{code}\""));
                                }
                            }
                        }
                        xinput::InputStateData::Button(b) => {
                            for button in 1u16..32 {
                                if b.buttons[(button / 8) as usize] & (1 << (button % 8)) != 0 {
                                    down.push(format!("\"b{button}\""));
                                }
                            }
                        }
                        _ => {}
                    }
                }
                format!("{{\"down\":[{}],\"t\":{}}}", down.join(","), now_ns())
            }
            "keysym" => {
                let reply = conn.get_keyboard_mapping(num(1) as u8, 1).unwrap().reply().unwrap();
                format!("{{\"keysym\":{}}}", reply.keysyms.first().copied().unwrap_or(0))
            }
            "sleep" => {
                std::thread::sleep(std::time::Duration::from_millis(num(1) as u64));
                "{\"ok\":true}".to_string()
            }
            "now" => format!("{{\"t\":{}}}", now_ns()),
            "servertime" => {
                // the server's clock now: a property change on our own window comes back stamped with it
                if marker == 0 {
                    marker = conn.generate_id().unwrap();
                    conn.create_window(0, marker, root, 0, 0, 1, 1, 0, xproto::WindowClass::INPUT_ONLY, 0,
                        &xproto::CreateWindowAux::new().event_mask(xproto::EventMask::PROPERTY_CHANGE)).unwrap();
                }
                conn.change_property8(xproto::PropMode::REPLACE, marker, xproto::AtomEnum::WM_NAME,
                    xproto::AtomEnum::STRING, b"t").unwrap();
                conn.flush().unwrap();
                let time;
                loop {
                    match conn.wait_for_event().unwrap() {
                        Event::PropertyNotify(e) if e.window == marker => { time = e.time; break; }
                        Event::XinputRawKeyPress(e) => { pending.push(("key_press", e.sourceid, e.time, u32::from(e.flags) & (1 << 16) != 0)); }
                        Event::XinputRawKeyRelease(e) => { pending.push(("key_release", e.sourceid, e.time, false)); }
                        Event::XinputRawButtonPress(e) => { pending.push(("button_press", e.sourceid, e.time, false)); }
                        Event::XinputRawButtonRelease(e) => { pending.push(("button_release", e.sourceid, e.time, false)); }
                        _ => {}
                    }
                }
                format!("{{\"server_ms\":{time},\"t\":{}}}", now_ns())
            }
            "timeline" => {
                // every raw key / button event since the last timeline, with its server time (ms)
                sync(&conn);
                while let Ok(Some(event)) = conn.poll_for_event() {
                    match event {
                        Event::XinputRawKeyPress(e) => pending.push(("key_press", e.sourceid, e.time, u32::from(e.flags) & (1 << 16) != 0)),
                        Event::XinputRawKeyRelease(e) => pending.push(("key_release", e.sourceid, e.time, false)),
                        Event::XinputRawButtonPress(e) => pending.push(("button_press", e.sourceid, e.time, false)),
                        Event::XinputRawButtonRelease(e) => pending.push(("button_release", e.sourceid, e.time, false)),
                        _ => {}
                    }
                }
                let items: Vec<String> = pending.drain(..).map(|(k, s, t, r)| format!("[{k:?},{s},{t},{r}]")).collect();
                format!("{{\"events\":[{}]}}", items.join(","))
            }
            other => format!("{{\"error\":\"unknown command {other}\"}}"),
        };
        println!("{answer}");
    }
}
