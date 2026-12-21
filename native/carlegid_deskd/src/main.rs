//! carlegid-deskd: CarlEgid's desktop helper, the hot paths of the real-time desktop agent on X11 / XWayland.
//!
//! Started by the engine only while a desktop session needs it (engine/tools/desktop/deskd_client.py), it inherits
//! two SOCK_SEQPACKET socketpairs (`ctl`, `act`) and two memfds (`held`: the held page, `frames`: the frame ring),
//! listens on nothing, opens no file and has no network code. It dies with the engine: EOF on `ctl`, or a parent
//! that changed (checked every 50 ms), makes it release every input, restore what it changed and exit.
//!
//!   carlegid-deskd --ctl FD --act FD --held FD --frames FD
//!   carlegid-deskd --version
//!
//! Threads: this one serves `ctl` (PING, STOP, RESUME, SHUTDOWN; the dead-man rule), the action thread serves
//! `act` (actions.rs, capture.rs), the monitor thread watches XI2 raw events for a takeover (monitor.rs); its raw events
//! are selected before HELLO, so the engine's first action already has its echo.

mod actions;
mod capture;
mod keymap;
mod ledger;
#[cfg(test)]
mod live_tests;
mod monitor;
mod proto;
mod state;
mod x;

use std::os::fd::{FromRawFd, OwnedFd};
use std::sync::atomic::Ordering;
use std::sync::{Arc, Mutex, TryLockError};
use std::time::Duration;

use rustix::event::{PollFd, PollFlags};
use x11rb::rust_connection::RustConnection;

use crate::state::{now_ns, HeldPage, Shared, FLAG_RUNNING, PAGE};
use crate::x::{ActX, Devices};

pub const VERSION: &str = env!("CARGO_PKG_VERSION");
const STOP_PARK_NS: u64 = 2_000_000;
const DEADMAN_NS: u64 = 300_000_000;
const POLL_MS: i64 = 50;

pub struct Helper {
    pub shared: Shared,
    pub act: Mutex<ActX>,
    pub emergency: Mutex<RustConnection>,
    pub ledger: Mutex<ledger::Ledger>,
    pub devices: Devices,
    pub ctl: OwnedFd,
}

pub struct Released {
    pub epoch: u32,
    pub count: u32,
    pub partial: bool,
    pub done_ns: u64,
}

/// STOP, a takeover, the dead-man rule and the end all come here: the epoch first (nothing old runs after it),
/// then the releases on the action connection once the action thread parks (it is at most one character away),
/// or on the reserved emergency connection when it does not park within 2 ms (the X server is not reading it).
pub fn stop_and_release(helper: &Helper) -> Released {
    let epoch = helper.shared.bump_epoch();
    let deadline = now_ns() + STOP_PARK_NS;
    loop {
        match helper.act.try_lock() {
            Ok(act) => {
                let count = x::release_on(&act.conn, &helper.shared, helper.devices, false);
                return Released { epoch, count, partial: false, done_ns: now_ns() };
            }
            Err(TryLockError::Poisoned(poisoned)) => {
                let act = poisoned.into_inner();
                let count = x::release_on(&act.conn, &helper.shared, helper.devices, false);
                return Released { epoch, count, partial: false, done_ns: now_ns() };
            }
            Err(TryLockError::WouldBlock) if now_ns() < deadline => std::thread::sleep(Duration::from_micros(50)),
            Err(TryLockError::WouldBlock) => break,
        }
    }
    let emergency = helper.emergency.lock().unwrap_or_else(|p| p.into_inner());
    let count = x::release_on(&emergency, &helper.shared, helper.devices, false);
    helper.shared.resweep.store(true, Ordering::Release);
    Released { epoch, count, partial: true, done_ns: now_ns() }
}

/// The end of the helper: everything released, the scratch keycodes given back. (Autorepeat is never touched:
/// the XTEST keyboard's own RepeatKeys does not govern its repeat, the master's does, and that is the owner's too:
/// docs/DESKD.md §7.2. No key stays down long enough to repeat: each character is pressed and released in one
/// flush, a held chord is released by STOP, a takeover, the 300 ms dead-man rule or the engine's own release.)
fn finish(helper: &Helper) {
    stop_and_release(helper);
    {
        let emergency = helper.emergency.lock().unwrap_or_else(|p| p.into_inner());
        x::release_on(&emergency, &helper.shared, helper.devices, true); // the full sweep: nothing is in a hurry now
    }
    if let Ok(mut act) = helper.act.try_lock() {
        let _ = act.restore_scratch(&helper.shared);
    }
    helper.shared.page.set_flag(FLAG_RUNNING, false);
}

struct Args {
    ctl: i32,
    act: i32,
    held: i32,
    frames: i32,
}

fn parse_args() -> Result<Args, String> {
    let mut args = Args { ctl: -1, act: -1, held: -1, frames: -1 };
    let mut items = std::env::args().skip(1);
    while let Some(item) = items.next() {
        let mut number = || items.next().and_then(|v| v.parse::<i32>().ok()).ok_or(format!("{item} needs a number"));
        match item.as_str() {
            "--ctl" => args.ctl = number()?,
            "--act" => args.act = number()?,
            "--held" => args.held = number()?,
            "--frames" => args.frames = number()?,
            "--version" => {
                println!("carlegid-deskd {VERSION} protocol {}.{}", proto::PROTO_MAJOR, proto::PROTO_MINOR);
                std::process::exit(0);
            }
            other => return Err(format!("unknown argument {other}")),
        }
    }
    if [args.ctl, args.act, args.held, args.frames].iter().any(|&fd| fd < 3) {
        return Err("--ctl, --act, --held and --frames are required (inherited descriptors)".into());
    }
    Ok(args)
}

/// Closes every inherited descriptor but stdio and ours (defence in depth: the engine passes only these).
fn close_others(keep: &[i32]) {
    let Ok(entries) = std::fs::read_dir("/proc/self/fd") else { return };
    let numbers: Vec<i32> = entries.filter_map(|e| e.ok()?.file_name().to_str()?.parse().ok()).collect();
    for fd in numbers {
        if fd > 2 && !keep.contains(&fd) && std::fs::metadata(format!("/proc/self/fd/{fd}")).is_ok() {
            drop(unsafe { OwnedFd::from_raw_fd(fd) });
        }
    }
}

fn fail(message: &str) -> ! {
    eprintln!("carlegid-deskd: {message}");
    std::process::exit(2);
}

fn main() {
    let args = parse_args().unwrap_or_else(|e| fail(&e));
    let _ = rustix::thread::set_no_new_privs(true);
    let parent = rustix::process::getppid().map(|p| p.as_raw_nonzero().get()).unwrap_or(0);
    close_others(&[args.ctl, args.act, args.held, args.frames]);
    let (ctl, act_fd, held_fd, frames_fd) = unsafe {
        (OwnedFd::from_raw_fd(args.ctl), OwnedFd::from_raw_fd(args.act), OwnedFd::from_raw_fd(args.held),
         OwnedFd::from_raw_fd(args.frames))
    };
    // the peer of ctl must be our parent, of our own user (a socketpair's credentials are its creator's)
    match rustix::net::sockopt::socket_peercred(&ctl) {
        Ok(cred) if cred.uid == rustix::process::geteuid() && cred.pid.as_raw_nonzero().get() == parent => {}
        _ => fail("the control socket's peer is not the parent process of this user: refused"),
    }
    let size = rustix::fs::fstat(&held_fd).map(|s| s.st_size as usize).unwrap_or(0);
    if size < PAGE {
        fail("the held page is too small");
    }
    let base = unsafe {
        rustix::mm::mmap(std::ptr::null_mut(), PAGE, rustix::mm::ProtFlags::READ | rustix::mm::ProtFlags::WRITE,
                         rustix::mm::MapFlags::SHARED, &held_fd, 0)
    }
    .unwrap_or_else(|_| fail("the held page cannot be mapped"));
    let page = unsafe { HeldPage::from_raw(base as *mut u8) };
    if !page.valid() {
        fail("the held page was not prepared by the engine");
    }
    let token = page.token();
    let shared = Shared::new(page);

    let (act_conn, root, width, height) = x::connect().unwrap_or_else(|e| fail(&format!("X: {e}")));
    let (devices, _) = x::discover_devices(&act_conn).unwrap_or_else(|e| fail(&format!("XInput 2: {e}")));
    let mut caps = proto::CAP_XTEST | proto::CAP_XKB;
    // the monitor listens BEFORE HELLO: no action can reach the server before the selection (monitor.rs)
    let monitor_conn = x::connect().unwrap_or_else(|e| fail(&format!("X: {e}"))).0;
    let listening = devices.xtest_keyboard != 0 && monitor::listen(&monitor_conn, root).is_ok();
    if listening {
        caps |= proto::CAP_XI2;
    }
    shared.page.set_devices(devices.xtest_keyboard, devices.xtest_pointer);
    shared.page.set_pid(std::process::id());
    let ring = shared.page.ring();
    let capture = capture::Capture::open(&frames_fd, ring).ok().flatten();
    if capture.is_some() {
        caps |= proto::CAP_SHM | proto::CAP_DAMAGE;
    }
    let emergency = x::connect().unwrap_or_else(|e| fail(&format!("X: {e}"))).0;
    let act = ActX::new(act_conn, root, devices).unwrap_or_else(|e| fail(&format!("X keymap: {e}")));
    let helper = Arc::new(Helper {
        shared,
        act: Mutex::new(act),
        emergency: Mutex::new(emergency),
        ledger: Mutex::new(ledger::Ledger::default()),
        devices,
        ctl,
    });
    helper.shared.page.set_flag(FLAG_RUNNING, true);
    caps |= proto::CAP_RANDR;
    let mut build = [0u8; 16];
    let version = VERSION.as_bytes();
    build[..version.len().min(16)].copy_from_slice(&version[..version.len().min(16)]);
    let hello = proto::Writer::new(proto::HELLO, 0, helper.shared.epoch())
        .u16(proto::PROTO_MINOR)
        .u16(0)
        .u32(caps)
        .u32(std::process::id())
        .bytes(&token)
        .bytes(&build)
        .u16(devices.xtest_keyboard)
        .u16(devices.xtest_pointer)
        .u16(width)
        .u16(height)
        .buf;
    if rustix::net::send(&helper.ctl, &hello, rustix::net::SendFlags::NOSIGNAL).is_err() {
        finish(&helper);
        std::process::exit(1);
    }
    {
        let helper = helper.clone();
        std::thread::Builder::new().name("act".into()).spawn(move || actions::act_loop(helper, act_fd, capture)).ok();
    }
    if listening {
        let helper = helper.clone();
        std::thread::Builder::new()
            .name("monitor".into())
            .spawn(move || monitor::monitor_loop(helper, monitor_conn))
            .ok();
    }
    control_loop(&helper, parent);
    finish(&helper);
    std::process::exit(0);
}

fn send(helper: &Helper, message: &[u8]) {
    let _ = rustix::net::send(&helper.ctl, message, rustix::net::SendFlags::NOSIGNAL);
}

/// The ctl thread: never blocked on X except the final sync of a release. Returns when the helper must end.
fn control_loop(helper: &Helper, parent: i32) {
    let mut buf = [0u8; proto::CTL_MAX];
    let mut resweeps: Vec<u64> = Vec::new();
    let timeout = rustix::time::Timespec { tv_sec: 0, tv_nsec: POLL_MS * 1_000_000 };
    loop {
        let ready = {
            let mut fds = [PollFd::new(&helper.ctl, PollFlags::IN)];
            let wait = if resweeps.is_empty() {
                timeout
            } else {
                rustix::time::Timespec { tv_sec: 0, tv_nsec: 5_000_000 }
            };
            match rustix::event::poll(&mut fds, Some(&wait)) {
                Ok(n) => n > 0,
                Err(rustix::io::Errno::INTR) => false,
                Err(_) => return,
            }
        };
        let now = now_ns();
        if helper.shared.resweep.swap(false, Ordering::AcqRel) {
            resweeps = vec![now + 20_000_000, now + 60_000_000]; // a killed writer's requests may still be in flight
        }
        if resweeps.first().is_some_and(|&at| now >= at) {
            resweeps.remove(0);
            let emergency = helper.emergency.lock().unwrap_or_else(|p| p.into_inner());
            x::release_on(&emergency, &helper.shared, helper.devices, true);
        }
        if rustix::process::getppid().map(|p| p.as_raw_nonzero().get()).unwrap_or(0) != parent {
            return; // the engine died and we were re-parented
        }
        let last_ping = helper.shared.last_ping_ns.load(Ordering::Acquire);
        if last_ping != 0 && now.saturating_sub(last_ping) > DEADMAN_NS && helper.shared.page.holds_anything()
            && !helper.shared.paused.swap(true, Ordering::AcqRel)
        {
            let released = stop_and_release(helper);
            send(helper, &proto::Writer::new(proto::DEADMAN, 0, released.epoch).u64(released.done_ns)
                .u16(released.count as u16).buf);
        }
        if !ready {
            continue;
        }
        let n = match rustix::net::recv(&helper.ctl, &mut buf[..], rustix::net::RecvFlags::DONTWAIT) {
            Ok((0, _)) => return, // EOF: the engine is gone
            Ok((n, _)) => n,
            Err(rustix::io::Errno::AGAIN) | Err(rustix::io::Errno::INTR) => continue,
            Err(_) => return,
        };
        let Some((header, _body)) = proto::Header::decode(&buf[..n]) else { continue };
        match header.kind {
            proto::PING => {
                helper.shared.last_ping_ns.store(now_ns(), Ordering::Release);
                send(helper, &proto::Writer::new(proto::PONG, header.seq, helper.shared.epoch())
                    .u16(helper.shared.page.held().len() as u16)
                    .u16(helper.shared.paused.load(Ordering::Acquire) as u16)
                    .u64(now_ns())
                    .buf);
            }
            proto::STOP => {
                let received = now_ns();
                let released = stop_and_release(helper);
                send(helper, &proto::Writer::new(proto::STOP_ACK, header.seq, released.epoch)
                    .u16(released.count as u16)
                    .u8(released.partial as u8)
                    .u8(0)
                    .u64(received)
                    .u64(released.done_ns)
                    .buf);
            }
            proto::RESUME => {
                if let Ok(mut ledger) = helper.ledger.lock() {
                    ledger.clear(); // paused and released: nothing of ours is still on its way
                }
                helper.shared.paused.store(false, Ordering::Release);
                send(helper, &proto::Writer::new(proto::RESUMED, header.seq, helper.shared.epoch()).buf);
            }
            proto::SHUTDOWN => {
                finish(helper);
                send(helper, &proto::Writer::new(proto::BYE, header.seq, helper.shared.epoch()).buf);
                std::process::exit(0);
            }
            _ => {}
        }
    }
}
