//! The action thread: requests on the `act` socket, executed on the action connection.
//!
//! Every input request carries the session's stop epoch; an old epoch is answered STALE_EPOCH without touching
//! X, and the epoch is checked again before EVERY X write, so a stop lands between two characters or two events,
//! never between a press and its release: each character's Shift/AltGr press, tap and releases go out in ONE
//! buffer and ONE flush. Events are written without a round trip each; one sync per primitive (and every 32
//! characters) surfaces errors and bounds the server's queue.

use std::os::fd::OwnedFd;
use std::sync::atomic::Ordering;
use std::sync::{Arc, MutexGuard};
use std::time::Duration;

use x11rb::connection::Connection;
use x11rb::protocol::xproto::{ConnectionExt as _, Rectangle};

use crate::capture::{Capture, Outcome, FORMAT_BGRX};
use crate::keymap::{self, KeyPress};
use crate::proto::{self, Header, Reader, Writer};
use crate::state::{now_ns, KIND_BUTTON, KIND_KEY};
use crate::x::{self, push_ledger, push_motion, sync, ActX, BUTTON_PRESS, BUTTON_RELEASE, KEY_PRESS, KEY_RELEASE, MOTION};
use crate::Helper;

const SYNC_EVERY: usize = 8;
const DRIFT_PX: i32 = 2;

pub fn act_loop(helper: Arc<Helper>, fd: OwnedFd, mut capture: Option<Capture>) {
    let mut buf = vec![0u8; proto::ACT_MAX];
    loop {
        let n = match rustix::net::recv(&fd, &mut buf[..], rustix::net::RecvFlags::empty()) {
            Ok((0, _)) | Err(_) => return, // the engine closed it: the ctl thread does the rest
            Ok((n, _)) => n,
        };
        let Some((header, body)) = Header::decode(&buf[..n]) else { continue };
        let reply = handle(&helper, header, body, &mut capture);
        let _ = rustix::net::send(&fd, &reply, rustix::net::SendFlags::NOSIGNAL);
    }
}

pub(crate) fn handle(helper: &Helper, header: Header, body: &[u8], capture: &mut Option<Capture>) -> Vec<u8> {
    let (seq, epoch) = (header.seq, header.epoch);
    let refuse = |status: u8, text: &str| proto::done(seq, helper.shared.epoch(), status, 0, 0, 0, text);
    match header.kind {
        proto::CAPTURE => return capture_reply(helper, header, body, capture),
        proto::FRAME_DONE => {
            if let (Some(capture), Some(slot)) = (capture.as_mut(), Reader::new(body).u8()) {
                capture.done(slot);
            }
            return refuse(proto::OK, "");
        }
        proto::STATE => return state_reply(helper, seq),
        _ => {}
    }
    if !helper.shared.current(epoch) {
        return refuse(proto::STALE_EPOCH, "stale epoch: a stop came after this action was planned");
    }
    if helper.shared.paused.load(Ordering::Acquire) {
        return refuse(proto::PAUSED, "paused: the owner took over or the engine went silent");
    }
    let mut reader = Reader::new(body);
    let result = match header.kind {
        proto::MOVE => move_to(helper, epoch, &mut reader, capture),
        proto::CLICK => click(helper, epoch, &mut reader, capture),
        proto::TYPE => type_text(helper, epoch, &mut reader),
        proto::KEYS => keys(helper, epoch, &mut reader),
        proto::DRAG => drag(helper, epoch, &mut reader, capture),
        proto::SCROLL => scroll(helper, epoch, &mut reader, capture),
        _ => Err(Failure(proto::BAD_REQUEST, 0, "unknown request".into())),
    };
    match result {
        Ok(count) => proto::done(seq, epoch, proto::OK, count, 0, 0, ""),
        Err(Failure(status, count, text)) => proto::done(seq, helper.shared.epoch(), status, count, 0, 0, &text),
    }
}

pub struct Failure(u8, u16, String);

type Done = Result<u16, Failure>;

fn bad(text: &str) -> Failure {
    Failure(proto::BAD_REQUEST, 0, text.into())
}

fn xfail(error: impl std::fmt::Display) -> Failure {
    Failure(proto::X_ERROR, 0, format!("X error: {error}"))
}

fn lock(helper: &Helper) -> MutexGuard<'_, ActX> {
    helper.act.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
}

fn check(helper: &Helper, epoch: u32, count: u16) -> Result<(), Failure> {
    if helper.shared.current(epoch) {
        Ok(())
    } else {
        Err(Failure(proto::STOPPED, count, "stopped".into()))
    }
}

fn fenced(helper: &Helper, observation: u32, capture: &Option<Capture>) -> Result<(), Failure> {
    if observation == 0 {
        return Ok(());
    }
    let generation = helper.shared.layout_gen.load(Ordering::Acquire);
    match capture {
        Some(capture) if capture.observation_valid(observation, generation) => Ok(()),
        _ => Err(Failure(proto::STALE_OBSERVATION, 0, "the screen layout changed since that observation".into())),
    }
}

/// Moves the pointer and checks it is where we put it (one QueryPointer, which also syncs the motion).
fn place(helper: &Helper, act: &mut ActX, x: i32, y: i32) -> Result<(), Failure> {
    push_motion(&helper.ledger, x, y);
    act.fake(MOTION, 0, 0, x, y).map_err(xfail)?;
    let pointer = act.conn.query_pointer(act.root).map_err(xfail)?.reply().map_err(xfail)?;
    act.pointer = (pointer.root_x as i32, pointer.root_y as i32);
    if (act.pointer.0 - x).abs() > DRIFT_PX || (act.pointer.1 - y).abs() > DRIFT_PX {
        return Err(Failure(proto::DRIFT, 0, format!("the pointer is at {:?}, not at ({x}, {y})", act.pointer)));
    }
    Ok(())
}

fn move_to(helper: &Helper, epoch: u32, reader: &mut Reader, capture: &Option<Capture>) -> Done {
    let (x, y, observation) = (reader.i32().ok_or(bad("x"))?, reader.i32().ok_or(bad("y"))?, reader.u32().unwrap_or(0));
    fenced(helper, observation, capture)?;
    let mut act = lock(helper);
    check(helper, epoch, 0)?;
    place(helper, &mut act, x, y)?;
    Ok(1)
}

/// warp + press + hold + release; the hold and the gap between clicks are server-side XTest delays, so no client
/// sleep sits between a press and its release.
fn click(helper: &Helper, epoch: u32, reader: &mut Reader, capture: &Option<Capture>) -> Done {
    let x = reader.i32().ok_or(bad("x"))?;
    let y = reader.i32().ok_or(bad("y"))?;
    let observation = reader.u32().ok_or(bad("observation"))?;
    let button = reader.u8().ok_or(bad("button"))?;
    let count = reader.u8().ok_or(bad("count"))?.clamp(1, 3);
    let hold = reader.u16().unwrap_or(8) as u32;
    let gap = reader.u16().unwrap_or(30) as u32;
    if !(1..=9).contains(&button) {
        return Err(bad("button"));
    }
    fenced(helper, observation, capture)?;
    let mut act = lock(helper);
    check(helper, epoch, 0)?;
    place(helper, &mut act, x, y)?;
    let slot = helper.shared.page.add(KIND_BUTTON, button).ok_or(bad("held table full"))?;
    for index in 0..count {
        push_ledger(&helper.ledger, BUTTON_PRESS, button as u32);
        push_ledger(&helper.ledger, BUTTON_RELEASE, button as u32);
        act.fake(BUTTON_PRESS, button, if index > 0 { gap } else { 0 }, 0, 0).map_err(xfail)?;
        act.fake(BUTTON_RELEASE, button, hold, 0, 0).map_err(xfail)?;
    }
    act.conn.flush().map_err(xfail)?;
    sync(&act.conn).map_err(xfail)?;
    helper.shared.page.remove(slot);
    Ok(count as u16)
}

struct Modifiers {
    shift: Option<u8>,
    level3: Option<u8>,
}

fn modifiers(act: &ActX) -> Modifiers {
    Modifiers { shift: act.keymap.keycode_of(keymap::XK_SHIFT_L), level3: act.keymap.keycode_of(keymap::XK_ISO_LEVEL3_SHIFT) }
}

fn resolve(act: &ActX, mods: &Modifiers, keysyms: &[u32], group: u8, caps: bool) -> Option<KeyPress> {
    for &sym in keysyms {
        if let Some((keycode, level)) = act.keymap.find(sym, group, caps) {
            let press = KeyPress { keycode, shift: level % 2 == 1, level3: level >= 2 };
            if (press.shift && mods.shift.is_none()) || (press.level3 && mods.level3.is_none()) {
                continue;
            }
            return Some(press);
        }
    }
    None
}

/// The keysyms of one character to type (None: a control character that is refused).
fn plan_char(c: char, shift_return: bool) -> Option<(Vec<u32>, bool)> {
    match c {
        '\n' | '\r' => Some((vec![keymap::XK_RETURN], shift_return)),
        '\t' => Some((vec![keymap::XK_TAB], false)),
        c if c.is_control() => None,
        c => Some((keymap::char_keysyms(c), false)),
    }
}

/// Sends one key (with its modifiers) as ONE buffer and ONE flush; the held page covers it while it is in flight.
fn tap(helper: &Helper, act: &ActX, mods: &[u8], keycode: u8, delay: u32) -> Result<(), Failure> {
    let mut slots = Vec::with_capacity(3);
    for &modifier in mods {
        slots.push(helper.shared.page.add(KIND_KEY, modifier).ok_or(bad("held table full"))?);
        push_ledger(&helper.ledger, KEY_PRESS, modifier as u32);
    }
    slots.push(helper.shared.page.add(KIND_KEY, keycode).ok_or(bad("held table full"))?);
    push_ledger(&helper.ledger, KEY_PRESS, keycode as u32);
    push_ledger(&helper.ledger, KEY_RELEASE, keycode as u32);
    for &modifier in mods.iter().rev() {
        push_ledger(&helper.ledger, KEY_RELEASE, modifier as u32);
    }
    for &modifier in mods {
        act.fake(KEY_PRESS, modifier, 0, 0, 0).map_err(xfail)?;
    }
    act.fake(KEY_PRESS, keycode, delay, 0, 0).map_err(xfail)?;
    act.fake(KEY_RELEASE, keycode, 0, 0, 0).map_err(xfail)?;
    for &modifier in mods.iter().rev() {
        act.fake(KEY_RELEASE, modifier, 0, 0, 0).map_err(xfail)?;
    }
    act.conn.flush().map_err(xfail)?;
    for slot in slots {
        helper.shared.page.remove(slot);
    }
    Ok(())
}

fn type_text(helper: &Helper, epoch: u32, reader: &mut Reader) -> Done {
    let gap = reader.u16().ok_or(bad("gap"))? as u32;
    let settle = Duration::from_millis(reader.u16().ok_or(bad("settle"))? as u64);
    let flags = reader.u16().ok_or(bad("flags"))?;
    let _ = reader.u16();
    let text = reader.text().ok_or(bad("text is not UTF-8"))?;
    let shift_return = flags & 1 != 0;
    let chars: Vec<char> = text.replace("\r\n", "\n").chars().collect();
    let mut plans = Vec::with_capacity(chars.len());
    for &c in &chars {
        plans.push(plan_char(c, shift_return).ok_or(bad("a control character cannot be typed"))?);
    }
    let (group, caps, mods) = {
        let mut act = lock(helper);
        act.drain_events();
        if act.keymap_dirty {
            act.refresh_keymap().map_err(xfail)?;
        }
        let (group, caps) = act.xkb_state();
        let mods = modifiers(&act);
        // the characters not on the layout get their scratch keycodes up front: one settle for all of them
        let mut bound = false;
        let mut missing: Vec<u32> = Vec::new();
        for (keysyms, _) in &plans {
            if resolve(&act, &mods, keysyms, group, caps).is_none() && !missing.contains(&keysyms[0]) {
                missing.push(keysyms[0]);
            }
        }
        for keysym in missing.into_iter().take(x::SCRATCH_POOL) {
            bound |= act.scratch_for(&helper.shared, keysym).map_err(xfail)?.1;
        }
        if bound {
            sync(&act.conn).map_err(xfail)?;
        }
        drop(act);
        if bound && !settle.is_zero() {
            std::thread::sleep(settle);
        }
        (group, caps, mods)
    };
    let mut typed: u16 = 0;
    let mut previous: u8 = 0;
    for (index, (keysyms, with_shift)) in plans.iter().enumerate() {
        check(helper, epoch, typed)?;
        let mut act = lock(helper);
        check(helper, epoch, typed)?;
        let press = match resolve(&act, &mods, keysyms, group, caps) {
            Some(press) => press,
            None => {
                let (keycode, fresh) = act.scratch_for(&helper.shared, keysyms[0]).map_err(xfail)?;
                if fresh {
                    sync(&act.conn).map_err(xfail)?;
                    drop(act);
                    std::thread::sleep(settle);
                    act = lock(helper);
                    check(helper, epoch, typed)?;
                }
                KeyPress { keycode, shift: false, level3: false }
            }
        };
        let mut held = Vec::with_capacity(2);
        if press.shift || *with_shift {
            held.extend(mods.shift);
        }
        if press.level3 {
            held.extend(mods.level3);
        }
        let delay = if press.keycode == previous { gap } else { 0 };
        tap(helper, &act, &held, press.keycode, delay)?;
        previous = press.keycode;
        typed = typed.saturating_add(1);
        if (index + 1) % SYNC_EVERY == 0 {
            sync(&act.conn).map_err(xfail)?;
        }
    }
    let act = lock(helper);
    sync(&act.conn).map_err(xfail)?;
    Ok(typed)
}

/// One combination ("ctrl+shift+t"): its keycodes in press order (modifiers first) and the implicit modifiers.
fn combo_keys(act: &mut ActX, helper: &Helper, combo: &str, mods: &Modifiers, group: u8) -> Result<Vec<u8>, Failure> {
    let mut keys = Vec::new();
    for part in combo.split('+').map(str::trim).filter(|p| !p.is_empty()) {
        let keysym = keymap::key_name_keysym(part).ok_or_else(|| bad(&format!("unknown key: {part}")))?;
        if keymap::is_modifier(keysym) {
            keys.push(act.keymap.keycode_of(keysym).ok_or_else(|| bad(&format!("no key for {part}")))?);
            continue;
        }
        let press = match resolve(act, mods, &[keysym], group, false) {
            Some(press) => press,
            None => KeyPress { keycode: act.scratch_for(&helper.shared, keysym).map_err(xfail)?.0, shift: false, level3: false },
        };
        if press.shift {
            keys.extend(mods.shift);
        }
        if press.level3 {
            keys.extend(mods.level3);
        }
        keys.push(press.keycode);
    }
    if keys.is_empty() {
        return Err(bad("no key"));
    }
    Ok(keys)
}

fn keys(helper: &Helper, epoch: u32, reader: &mut Reader) -> Done {
    let hold = reader.u16().ok_or(bad("hold"))? as u64;
    let _ = reader.u16();
    let text = reader.text().ok_or(bad("keys are not UTF-8"))?.to_string();
    let mut done: u16 = 0;
    for combo in text.split_whitespace() {
        let mut act = lock(helper);
        check(helper, epoch, done)?;
        act.drain_events();
        if act.keymap_dirty {
            act.refresh_keymap().map_err(xfail)?;
        }
        let (group, _) = act.xkb_state();
        let mods = modifiers(&act);
        let codes = combo_keys(&mut act, helper, combo, &mods, group)?;
        if hold == 0 {
            let (last, before) = codes.split_last().expect("not empty");
            tap(helper, &act, before, *last, 0)?;
            sync(&act.conn).map_err(xfail)?;
        } else {
            // a held chord: pressed, then the lock is given back while it is held, so a stop can release it
            let mut slots = Vec::new();
            for &code in &codes {
                slots.push(helper.shared.page.add(KIND_KEY, code).ok_or(bad("held table full"))?);
                push_ledger(&helper.ledger, KEY_PRESS, code as u32);
                act.fake(KEY_PRESS, code, 0, 0, 0).map_err(xfail)?;
            }
            act.conn.flush().map_err(xfail)?;
            sync(&act.conn).map_err(xfail)?;
            drop(act);
            helper.shared.chord_held.store(true, Ordering::Release);
            let held = hold_chord(helper, epoch, done, hold);
            let act = lock(helper);
            let checked = check(helper, epoch, done);
            helper.shared.chord_held.store(false, Ordering::Release);
            held?;
            checked?;
            for &code in codes.iter().rev() {
                push_ledger(&helper.ledger, KEY_RELEASE, code as u32);
                act.fake(KEY_RELEASE, code, 0, 0, 0).map_err(xfail)?;
            }
            act.conn.flush().map_err(xfail)?;
            for slot in slots {
                helper.shared.page.remove(slot);
            }
            sync(&act.conn).map_err(xfail)?;
        }
        done += 1;
    }
    Ok(done)
}

/// Waits while a chord is held; a stop ends the wait (the stop routine released the chord).
fn hold_chord(helper: &Helper, epoch: u32, done: u16, hold: u64) -> Result<(), Failure> {
    let until = now_ns() + hold * 1_000_000;
    while now_ns() < until {
        check(helper, epoch, done)?;
        std::thread::sleep(Duration::from_millis(1));
    }
    Ok(())
}

fn drag(helper: &Helper, epoch: u32, reader: &mut Reader, capture: &Option<Capture>) -> Done {
    let (x0, y0) = (reader.i32().ok_or(bad("x0"))?, reader.i32().ok_or(bad("y0"))?);
    let (x1, y1) = (reader.i32().ok_or(bad("x1"))?, reader.i32().ok_or(bad("y1"))?);
    let observation = reader.u32().ok_or(bad("observation"))?;
    let button = reader.u8().ok_or(bad("button"))?;
    let steps = reader.u8().ok_or(bad("steps"))?.max(1) as i32;
    let duration = reader.u16().ok_or(bad("duration"))? as u64;
    fenced(helper, observation, capture)?;
    let mut act = lock(helper);
    check(helper, epoch, 0)?;
    place(helper, &mut act, x0, y0)?;
    let slot = helper.shared.page.add(KIND_BUTTON, button).ok_or(bad("held table full"))?;
    push_ledger(&helper.ledger, BUTTON_PRESS, button as u32);
    act.fake(BUTTON_PRESS, button, 0, 0, 0).map_err(xfail)?;
    act.conn.flush().map_err(xfail)?;
    drop(act);
    let pause = Duration::from_nanos(duration * 1_000_000 / steps as u64);
    for step in 1..=steps {
        std::thread::sleep(pause);
        let act = lock(helper);
        check(helper, epoch, 0)?; // stopped mid-drag: the stop routine released the button
        let (x, y) = (x0 + (x1 - x0) * step / steps, y0 + (y1 - y0) * step / steps);
        push_motion(&helper.ledger, x, y);
        act.fake(MOTION, 0, 0, x, y).map_err(xfail)?;
        act.conn.flush().map_err(xfail)?;
    }
    let act = lock(helper);
    check(helper, epoch, 0)?;
    push_ledger(&helper.ledger, BUTTON_RELEASE, button as u32);
    act.fake(BUTTON_RELEASE, button, 0, 0, 0).map_err(xfail)?;
    act.conn.flush().map_err(xfail)?;
    helper.shared.page.remove(slot);
    sync(&act.conn).map_err(xfail)?;
    Ok(1)
}

fn scroll(helper: &Helper, epoch: u32, reader: &mut Reader, capture: &Option<Capture>) -> Done {
    let (x, y) = (reader.i32().ok_or(bad("x"))?, reader.i32().ok_or(bad("y"))?);
    let observation = reader.u32().ok_or(bad("observation"))?;
    let dy = reader.i16().ok_or(bad("dy"))?.clamp(-20, 20);
    let dx = reader.i16().unwrap_or(0).clamp(-20, 20);
    fenced(helper, observation, capture)?;
    let mut act = lock(helper);
    check(helper, epoch, 0)?;
    place(helper, &mut act, x, y)?;
    let mut notches = 0u16;
    for (amount, negative, positive) in [(dy, 4u8, 5u8), (dx, 6u8, 7u8)] {
        let button = if amount < 0 { negative } else { positive };
        for _ in 0..amount.unsigned_abs() {
            push_ledger(&helper.ledger, BUTTON_PRESS, button as u32);
            push_ledger(&helper.ledger, BUTTON_RELEASE, button as u32);
            act.fake(BUTTON_PRESS, button, 0, 0, 0).map_err(xfail)?;
            act.fake(BUTTON_RELEASE, button, 0, 0, 0).map_err(xfail)?;
            notches += 1;
        }
    }
    act.conn.flush().map_err(xfail)?;
    sync(&act.conn).map_err(xfail)?;
    Ok(notches)
}

fn capture_reply(helper: &Helper, header: Header, body: &[u8], capture: &mut Option<Capture>) -> Vec<u8> {
    let mut reader = Reader::new(body);
    let flags = reader.u16().unwrap_or(0);
    let force = flags & 1 != 0;
    // bit 1: a region follows (x, y, width, height); without it, the whole screen
    let region = if flags & 2 != 0 {
        match (reader.i16(), reader.i16(), reader.u16(), reader.u16()) {
            (Some(x), Some(y), Some(width), Some(height)) => Some(Rectangle { x, y, width, height }),
            _ => return proto::done(header.seq, helper.shared.epoch(), proto::BAD_REQUEST, 0, 0, 0, "short region"),
        }
    } else {
        None
    };
    let epoch = helper.shared.epoch();
    let Some(capture) = capture.as_mut() else {
        return proto::done(header.seq, epoch, proto::UNSUPPORTED, 0, 0, 0, "no MIT-SHM 1.2 capture here");
    };
    match capture.capture(force, &helper.shared.layout_gen, region) {
        Ok(Outcome::Unchanged(seq)) => {
            helper.shared.stats_unchanged.fetch_add(1, Ordering::Relaxed);
            Writer::new(proto::UNCHANGED, header.seq, epoch).u32(seq).buf
        }
        Ok(Outcome::Frame(frame)) => {
            helper.shared.stats_frames.fetch_add(1, Ordering::Relaxed);
            Writer::new(proto::FRAME, header.seq, epoch)
                .u8(frame.slot)
                .u8(FORMAT_BGRX)
                .u16(0)
                .u32(frame.seq)
                .u16(frame.width)
                .u16(frame.height)
                .u32(frame.stride)
                .u64(frame.offset)
                .u32(frame.layout_gen)
                .i16(frame.dirty.x)
                .i16(frame.dirty.y)
                .u16(frame.dirty.width)
                .u16(frame.dirty.height)
                .u32(frame.grab_us)
                .i16(frame.x)
                .i16(frame.y)
                .buf
        }
        Ok(Outcome::Busy) => proto::done(header.seq, epoch, proto::BUSY, 0, 0, 0, "every frame slot is held by the engine"),
        Ok(Outcome::Refused(why)) => proto::done(header.seq, epoch, proto::BAD_REQUEST, 0, 0, 0, &why),
        Err(error) => proto::done(header.seq, epoch, proto::X_ERROR, 0, 0, 0, &format!("capture failed: {error}")),
    }
}

fn rss_kb() -> u32 {
    std::fs::read_to_string("/proc/self/status")
        .ok()
        .and_then(|status| {
            status.lines().find(|l| l.starts_with("VmRSS:")).and_then(|l| l.split_whitespace().nth(1)?.parse().ok())
        })
        .unwrap_or(0)
}

fn state_reply(helper: &Helper, seq: u32) -> Vec<u8> {
    let shared = &helper.shared;
    Writer::new(proto::STATE_REPLY, seq, shared.epoch())
        .u32(rss_kb())
        .u16(shared.page.held().len() as u16)
        .u16(lock(helper).scratch.len() as u16)
        .u32(shared.stats_frames.load(Ordering::Relaxed))
        .u32(shared.stats_unchanged.load(Ordering::Relaxed))
        .u32(shared.stats_takeovers.load(Ordering::Relaxed))
        .u32(shared.layout_gen.load(Ordering::Relaxed))
        .u8(shared.paused.load(Ordering::Relaxed) as u8)
        .u8((shared.page.flags() & crate::state::FLAG_RUNNING != 0) as u8)
        .u16(helper.ledger.lock().map(|l| l.len() as u16).unwrap_or(0))
        .buf
}
