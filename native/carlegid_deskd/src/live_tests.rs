//! Live checks of the takeover monitor in a PRIVATE Xvfb (`-displayfd`: a free display number, never the owner's):
//! the helper's threads are assembled in-process as main() assembles them (`monitor::listen` before the first action,
//! then `monitor::monitor_loop`), the actions go through the action thread's own `actions::handle`, and the other
//! side of the socket plays the engine. Both sides of the takeover rule are checked:
//!   - no false alarm: a fresh helper whose FIRST action is sent at once, on a machine kept busy, sees the echo of
//!     every event of its own (the 2026-12-21 "foreign XTest" refusals: docs/DESKD.md §8)
//!   - true takeovers still caught: another program's XTest on our own master, a press of the owner's device (a
//!     second master pair), the owner's pointer motion, and a foreign press in the middle of our own typing
//! Skipped (a passing no-op, with a note on stderr) when Xvfb is not installed.

use std::io::{BufRead, BufReader};
use std::os::fd::OwnedFd;
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use x11rb::connection::Connection;
use x11rb::protocol::xinput::{self, ConnectionExt as _};
use x11rb::protocol::xtest::ConnectionExt as _;
use x11rb::rust_connection::RustConnection;

use crate::proto::{self, Header, Reader, Writer};
use crate::state::{now_ns, HeldPage, Shared, PAGE};
use crate::x::{self, ActX};
use crate::{actions, ledger, monitor, Helper};

struct Xvfb {
    child: Child,
    display: String,
}

impl Xvfb {
    fn start() -> Option<Xvfb> {
        let mut child = Command::new("Xvfb")
            .args(["-displayfd", "1", "-screen", "0", "1280x800x24", "-nolisten", "tcp", "-noreset"])
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
            .ok()?;
        let mut line = String::new();
        BufReader::new(child.stdout.take()?).read_line(&mut line).ok()?;
        let number = line.trim();
        if number.is_empty() || !number.chars().all(|c| c.is_ascii_digit()) {
            let _ = child.kill();
            let _ = child.wait();
            return None;
        }
        let display = format!(":{number}");
        // never the owner's screen
        assert_ne!(Some(display.as_str()), std::env::var("DISPLAY").ok().as_deref(), "not a private display");
        Some(Xvfb { child, display })
    }
}

impl Drop for Xvfb {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

fn xvfb_or_skip(test: &str) -> Option<Xvfb> {
    let server = Xvfb::start();
    if server.is_none() {
        eprintln!("{test}: skipped, no Xvfb here");
    }
    server
}

/// Keeps every CPU busy while alive: the monitor thread has to fight for its turn, as under the bench's load.
struct Load {
    stop: Arc<AtomicBool>,
    threads: Vec<std::thread::JoinHandle<()>>,
}

impl Load {
    fn start() -> Load {
        let stop = Arc::new(AtomicBool::new(false));
        let count = std::thread::available_parallelism().map(|n| n.get()).unwrap_or(4);
        let threads = (0..count)
            .map(|_| {
                let stop = stop.clone();
                std::thread::spawn(move || {
                    let mut x = 1u64;
                    while !stop.load(Ordering::Relaxed) {
                        for _ in 0..10_000 {
                            x = x.wrapping_mul(6364136223846793005).wrapping_add(1);
                        }
                        std::hint::black_box(x);
                    }
                })
            })
            .collect();
        Load { stop, threads }
    }
}

impl Drop for Load {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::Relaxed);
        for thread in self.threads.drain(..) {
            let _ = thread.join();
        }
    }
}

/// A helper assembled as main() does, on `display`; `engine` is the engine's end of `ctl`.
struct Live {
    helper: Arc<Helper>,
    engine: OwnedFd,
    seq: u32,
}

impl Live {
    fn start(display: &str) -> Live {
        let memory: &'static mut [u64] = Box::leak(vec![0u64; PAGE / 8].into_boxed_slice());
        let page = unsafe { HeldPage::from_raw(memory.as_mut_ptr() as *mut u8) };
        let (act_conn, root, _, _) = x::connect_to(Some(display)).expect("X");
        let (devices, _) = x::discover_devices(&act_conn).expect("XInput 2");
        assert_ne!(devices.xtest_keyboard, 0, "Xvfb has an XTEST keyboard");
        let monitor_conn = x::connect_to(Some(display)).expect("X").0;
        monitor::listen(&monitor_conn, root).expect("XI 2.2 raw events"); // before any action, as in main()
        let emergency = x::connect_to(Some(display)).expect("X").0;
        let (ctl, engine) = rustix::net::socketpair(rustix::net::AddressFamily::UNIX,
            rustix::net::SocketType::SEQPACKET, rustix::net::SocketFlags::CLOEXEC, None).expect("socketpair");
        let helper = Arc::new(Helper {
            shared: Shared::new(page),
            act: Mutex::new(ActX::new(act_conn, root, devices).expect("keymap")),
            emergency: Mutex::new(emergency),
            ledger: Mutex::new(ledger::Ledger::default()),
            devices,
            ctl,
        });
        let monitored = helper.clone();
        std::thread::spawn(move || monitor::monitor_loop(monitored, monitor_conn));
        Live { helper, engine, seq: 0 }
    }

    /// One action through the action thread's own handler; the DONE status.
    fn act(&mut self, request: Writer) -> u8 {
        self.seq += 1;
        let (header, body) = Header::decode(&request.buf).expect("header");
        let header = Header { seq: self.seq, epoch: self.helper.shared.epoch(), ..header };
        let reply = actions::handle(&self.helper, header, body, &mut None);
        let (_, body) = Header::decode(&reply).expect("reply");
        Reader::new(body).u8().expect("status")
    }

    fn click(&mut self, x: i32, y: i32) -> u8 {
        self.act(Writer::new(proto::CLICK, 0, 0).u32(x as u32).u32(y as u32).u32(0).u8(1).u8(1).u16(8).u16(30))
    }

    fn type_text(&mut self, text: &str) -> u8 {
        self.act(Writer::new(proto::TYPE, 0, 0).u16(2).u16(0).u16(0).u16(0).bytes(text.as_bytes()))
    }

    fn keys(&mut self, combos: &str) -> u8 {
        self.act(Writer::new(proto::KEYS, 0, 0).u16(0).u16(0).bytes(combos.as_bytes()))
    }

    fn scroll(&mut self, x: i32, y: i32, dy: i16) -> u8 {
        self.act(Writer::new(proto::SCROLL, 0, 0).u32(x as u32).u32(y as u32).u32(0).i16(dy).i16(0))
    }

    /// The next TAKEOVER on ctl within `wait`: (kind, source, seen_ns, released_ns).
    fn takeover(&self, wait: Duration) -> Option<(u8, u16, u64, u64)> {
        let deadline = now_ns() + wait.as_nanos() as u64;
        let mut buf = [0u8; proto::CTL_MAX];
        while now_ns() < deadline {
            match rustix::net::recv(&self.engine, &mut buf[..], rustix::net::RecvFlags::DONTWAIT) {
                Ok((n, _)) if n > 0 => {
                    if let Some((header, body)) = Header::decode(&buf[..n]) {
                        if header.kind == proto::TAKEOVER {
                            let mut r = Reader::new(body);
                            let (kind, _partial, source) = (r.u8()?, r.u8()?, r.u16()?);
                            let mut u64 = || Some(r.u32()? as u64 | (r.u32()? as u64) << 32);
                            return Some((kind, source, u64()?, u64()?));
                        }
                    }
                }
                _ => std::thread::sleep(Duration::from_micros(200)),
            }
        }
        None
    }

    /// The ledger drained: every event of ours that has an echo came back (up to `wait`).
    fn drained(&self, wait: Duration) -> usize {
        let deadline = now_ns() + wait.as_nanos() as u64;
        loop {
            let left = self.helper.ledger.lock().map(|l| l.len()).unwrap_or(usize::MAX);
            if left == 0 || now_ns() >= deadline {
                return left;
            }
            std::thread::sleep(Duration::from_millis(1));
        }
    }

    /// What the engine's RESUME does.
    fn resume(&self) {
        self.helper.ledger.lock().unwrap().clear();
        self.helper.shared.paused.store(false, Ordering::Release);
    }
}

/// One XTest event, synced; returns the time just before it was written.
fn fake(conn: &RustConnection, root: u32, kind: u8, detail: u8, x: i16, y: i16) -> u64 {
    let before = now_ns();
    conn.xtest_fake_input(kind, detail, 0, if kind == x::MOTION { root } else { x11rb::NONE }, x, y, 0).unwrap();
    conn.flush().unwrap();
    x::sync(conn).unwrap();
    before
}

/// A second master pair, "the owner's" hand; its connection's core events go through ITS XTEST slaves.
fn owner_connection(display: &str) -> (RustConnection, u32, u16) {
    let (conn, root, _, _) = x::connect_to(Some(display)).unwrap();
    conn.xinput_xi_query_version(2, 2).unwrap().reply().unwrap();
    let name = b"owner".to_vec();
    let len = ((8 + (name.len() + 3) / 4 * 4) / 4) as u16;
    let change = xinput::HierarchyChange { len, data: xinput::HierarchyChangeData::AddMaster(
        xinput::HierarchyChangeDataAddMaster { send_core: true, enable: true, name }) };
    conn.xinput_xi_change_hierarchy(&[change]).unwrap();
    x::sync(&conn).unwrap();
    let infos = conn.xinput_xi_query_device(0u16).unwrap().reply().unwrap().infos;
    let master = infos.iter().find(|d| d.name == b"owner pointer").map(|d| d.deviceid).unwrap();
    conn.xinput_xi_set_client_pointer(x11rb::NONE, master).unwrap();
    x::sync(&conn).unwrap();
    let (devices, _) = x::discover_devices(&conn).unwrap();
    assert_eq!(devices.master_pointer, master);
    (conn, root, devices.xtest_keyboard)
}

#[test]
fn an_input_processed_before_the_selection_never_comes_back() {
    // why listen() must come before HELLO: the server delivers a raw event only to the clients that had
    // selected it when it processed the input
    let Some(server) = xvfb_or_skip("an_input_processed_before_the_selection_never_comes_back") else { return };
    let (sender, root, _, _) = x::connect_to(Some(&server.display)).unwrap();
    fake(&sender, root, x::KEY_PRESS, 38, 0, 0);
    fake(&sender, root, x::KEY_RELEASE, 38, 0, 0);
    let listener = x::connect_to(Some(&server.display)).unwrap().0;
    monitor::listen(&listener, root).unwrap();
    fake(&sender, root, x::KEY_PRESS, 39, 0, 0);
    fake(&sender, root, x::KEY_RELEASE, 39, 0, 0);
    x::sync(&listener).unwrap();
    let mut presses = Vec::new();
    while let Ok(Some(event)) = listener.poll_for_event() {
        if let x11rb::protocol::Event::XinputRawKeyPress(e) = event {
            presses.push(e.detail);
        }
    }
    assert_eq!(presses, vec![39], "only the press processed after the selection is delivered");
}

#[test]
fn own_first_inputs_of_a_fresh_helper_are_never_a_takeover_under_load() {
    let Some(server) = xvfb_or_skip("own_first_inputs_of_a_fresh_helper_are_never_a_takeover_under_load") else {
        return;
    };
    let _load = Load::start();
    for round in 0..40 {
        let mut live = Live::start(&server.display);
        // the first action at once, as the engine sends it right after HELLO
        assert_eq!(live.click(200 + round * 7, 150), proto::OK);
        assert_eq!(live.type_text("abc"), proto::OK);
        assert_eq!(live.keys("ctrl+a BackSpace"), proto::OK);
        assert_eq!(live.scroll(300, 200 + round, -2), proto::OK);
        let left = live.drained(Duration::from_secs(2));
        assert_eq!(live.takeover(Duration::from_millis(20)), None, "round {round}: our own input called foreign");
        assert_eq!(left, 0, "round {round}: an event of ours never came back");
        assert_eq!(live.helper.shared.stats_takeovers.load(Ordering::Relaxed), 0);
    }
}

#[test]
fn foreign_input_still_takes_over_at_once() {
    let Some(server) = xvfb_or_skip("foreign_input_still_takes_over_at_once") else { return };
    let mut live = Live::start(&server.display);
    let ours = live.helper.devices;
    assert_eq!(live.click(100, 100), proto::OK);
    assert_eq!(live.drained(Duration::from_secs(2)), 0);

    // another program's XTest on OUR master pair: same device as ours, no ledger entry
    let (other, root, _, _) = x::connect_to(Some(&server.display)).unwrap();
    let sent = fake(&other, root, x::KEY_PRESS, 38, 0, 0);
    fake(&other, root, x::KEY_RELEASE, 38, 0, 0);
    let (kind, source, seen, released) = live.takeover(Duration::from_secs(2)).expect("foreign XTest seen");
    assert_eq!((kind, source), (proto::TK_FOREIGN_XTEST, ours.xtest_keyboard));
    assert!(seen >= sent && released >= seen, "seen after the press, released after seen");
    assert!(released - sent < 100_000_000, "released {} ms after the press", (released - sent) as f64 / 1e6);
    assert_eq!(live.click(120, 100), proto::PAUSED, "paused until the owner resumes");
    live.resume();

    // the owner's own device (a second master pair): a key press, then a pointer motion
    let (owner, root, owner_keyboard) = owner_connection(&server.display);
    assert_ne!(owner_keyboard, ours.xtest_keyboard);
    let sent = fake(&owner, root, x::KEY_PRESS, 40, 0, 0);
    fake(&owner, root, x::KEY_RELEASE, 40, 0, 0);
    let (kind, source, _, released) = live.takeover(Duration::from_secs(2)).expect("owner's key seen");
    assert_eq!((kind, source), (proto::TK_KEY, owner_keyboard));
    assert!(released - sent < 100_000_000);
    live.resume();
    let sent = fake(&owner, root, x::MOTION, 0, 600, 500);
    let (kind, _, _, released) = live.takeover(Duration::from_secs(2)).expect("owner's motion seen");
    assert_eq!(kind, proto::TK_MOTION);
    assert!(released - sent < 100_000_000);
    live.resume();

    // a foreign press in the middle of our own long typing (under load): seen, our typing stopped
    let _load = Load::start();
    let (helper, watched) = (live.helper.clone(), live.helper.clone());
    let typing = std::thread::spawn(move || {
        let mut typist = Live { helper, engine: rustix::io::dup(&live.engine).unwrap(), seq: 1000 };
        let status = typist.type_text(&"lorem ipsum dolor sit amet ".repeat(80));
        (status, live)
    });
    let deadline = now_ns() + 2_000_000_000;
    while watched.ledger.lock().unwrap().len() == 0 && now_ns() < deadline {
        std::hint::spin_loop(); // until our typing is under way
    }
    fake(&other, root, x::KEY_PRESS, 38, 0, 0);
    fake(&other, root, x::KEY_RELEASE, 38, 0, 0);
    let (status, live) = typing.join().unwrap();
    let (kind, source, _, _) = live.takeover(Duration::from_secs(2)).expect("foreign press during typing seen");
    assert_eq!((kind, source), (proto::TK_FOREIGN_XTEST, ours.xtest_keyboard));
    assert!(status == proto::STOPPED || status == proto::OK, "status {status}"); // OK: it ended first
}

#[test]
fn a_modifier_pressed_while_it_is_down_makes_no_raw_event() {
    // the known gap (docs/DESKD.md §8, §11): another program's press of a modifier our device already holds is
    // dropped by the server, so no raw event can show it; a plain key comes back repeat-flagged, and is seen
    let Some(server) = xvfb_or_skip("a_modifier_pressed_while_it_is_down_makes_no_raw_event") else { return };
    let (ours, root, _, _) = x::connect_to(Some(&server.display)).unwrap();
    let (other, _, _, _) = x::connect_to(Some(&server.display)).unwrap();
    let listener = x::connect_to(Some(&server.display)).unwrap().0;
    monitor::listen(&listener, root).unwrap();
    let shift = crate::x::read_keymap(&ours).unwrap().keycode_of(crate::keymap::XK_SHIFT_L).unwrap();
    let presses = |listener: &RustConnection| {
        x::sync(listener).unwrap();
        let mut seen = Vec::new();
        while let Ok(Some(event)) = listener.poll_for_event() {
            if let x11rb::protocol::Event::XinputRawKeyPress(e) = event {
                seen.push(e.detail as u8);
            }
        }
        seen
    };
    fake(&ours, root, x::KEY_PRESS, shift, 0, 0);
    fake(&other, root, x::KEY_PRESS, shift, 0, 0); // the other program's press: dropped
    fake(&other, root, x::KEY_RELEASE, shift, 0, 0);
    fake(&ours, root, x::KEY_RELEASE, shift, 0, 0);
    assert_eq!(presses(&listener), vec![shift], "only our own press of the modifier is seen");
    fake(&ours, root, x::KEY_PRESS, 38, 0, 0);
    fake(&other, root, x::KEY_PRESS, 38, 0, 0); // a plain key: delivered, repeat-flagged
    fake(&other, root, x::KEY_RELEASE, 38, 0, 0);
    fake(&ours, root, x::KEY_RELEASE, 38, 0, 0);
    assert_eq!(presses(&listener), vec![38, 38]);
}
