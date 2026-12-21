//! X11 plumbing shared by the threads: connections, the XTEST devices the helper injects through, the injection
//! primitives on the action connection, the release routine and the scratch keysyms.

use x11rb::connection::Connection;
use x11rb::protocol::xinput::{self, ConnectionExt as _};
use x11rb::protocol::xkb::{self, ConnectionExt as _};
use x11rb::protocol::xproto::{self, ConnectionExt as _};
use x11rb::protocol::xtest::ConnectionExt as _;
use x11rb::rust_connection::RustConnection;

use crate::keymap::{self, Keymap};
use crate::ledger::{Kind, Ledger};
use crate::state::{now_ns, Shared, KIND_KEY};

pub const KEY_PRESS: u8 = 2;
pub const KEY_RELEASE: u8 = 3;
pub const BUTTON_PRESS: u8 = 4;
pub const BUTTON_RELEASE: u8 = 5;
pub const MOTION: u8 = 6;
pub const SCRATCH_POOL: usize = crate::state::SCRATCH_SLOTS;

pub type XResult<T> = Result<T, Box<dyn std::error::Error + Send + Sync>>;

pub fn connect() -> XResult<(RustConnection, u32, u16, u16)> {
    connect_to(None)
}

/// `connect()` to a named display (None: $DISPLAY); the live tests name their private Xvfb.
pub fn connect_to(display: Option<&str>) -> XResult<(RustConnection, u32, u16, u16)> {
    let (conn, screen) = x11rb::connect(display)?;
    let root = &conn.setup().roots[screen];
    let info = (root.root, root.width_in_pixels, root.height_in_pixels);
    Ok((conn, info.0, info.1, info.2))
}

/// The XTEST slave devices of the master pair this connection's events go through (its ClientPointer): ONLY
/// these are candidates for "ours"; every other device, other XTEST devices included, is foreign.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct Devices {
    pub master_pointer: u16,
    pub master_keyboard: u16,
    pub xtest_pointer: u16,
    pub xtest_keyboard: u16,
}

pub fn discover_devices(conn: &RustConnection) -> XResult<(Devices, Vec<xinput::XIDeviceInfo>)> {
    conn.xinput_xi_query_version(2, 2)?.reply()?;
    let chosen = conn.xinput_xi_get_client_pointer(x11rb::NONE)?.reply()?; // this client's own
    let all = conn.xinput_xi_query_device(0u16)?.reply()?.infos;
    // none chosen: the server routes core events through the first master pointer (the virtual core pointer)
    let first = all.iter().find(|d| d.type_ == xinput::DeviceType::MASTER_POINTER).map(|d| d.deviceid).unwrap_or(2);
    let pointer = if chosen.set && chosen.deviceid != 0 { chosen.deviceid } else { first };
    let mut devices = Devices { master_pointer: pointer, ..Default::default() };
    if let Some(master) = all.iter().find(|d| d.deviceid == pointer) {
        devices.master_keyboard = master.attachment;
    }
    for device in &all {
        let name = String::from_utf8_lossy(&device.name);
        if device.attachment == devices.master_pointer && device.type_ == xinput::DeviceType::SLAVE_POINTER
            && name.ends_with("XTEST pointer")
        {
            devices.xtest_pointer = device.deviceid;
        }
        if device.attachment == devices.master_keyboard && device.type_ == xinput::DeviceType::SLAVE_KEYBOARD
            && name.ends_with("XTEST keyboard")
        {
            devices.xtest_keyboard = device.deviceid;
        }
    }
    Ok((devices, all))
}

pub fn read_keymap(conn: &RustConnection) -> XResult<Keymap> {
    let setup = conn.setup();
    let (min, max) = (setup.min_keycode, setup.max_keycode);
    let reply = conn.get_keyboard_mapping(min, max - min + 1)?.reply()?;
    Ok(Keymap::new(min, reply.keysyms_per_keycode as usize, reply.keysyms))
}

/// One round trip: everything sent before it has been processed by the server when it returns.
pub fn sync(conn: &RustConnection) -> XResult<()> {
    conn.get_input_focus()?.reply()?;
    Ok(())
}

#[derive(Debug, Clone, Copy)]
pub struct Scratch {
    pub keycode: u8,
    pub keysym: u32,
    pub used: u64,
}

/// The action connection and what it caches. Owned behind a mutex: an action holds it for ONE character or
/// event batch at a time, so a stop always gets it within one character.
pub struct ActX {
    pub conn: RustConnection,
    pub root: u32,
    pub keymap: Keymap,
    pub keymap_dirty: bool,
    pub scratch: Vec<Scratch>,
    pub vacant: Vec<u8>,
    pub pointer: (i32, i32),
    pub devices: Devices,
    pub use_counter: u64,
}

impl ActX {
    pub fn new(conn: RustConnection, root: u32, devices: Devices) -> XResult<Self> {
        let keymap = read_keymap(&conn)?;
        let vacant = keymap.vacant();
        Ok(ActX { conn, root, keymap, keymap_dirty: false, scratch: Vec::new(), vacant, pointer: (-1, -1), devices,
                  use_counter: 0 })
    }

    pub fn fake(&self, kind: u8, detail: u8, delay_ms: u32, x: i32, y: i32) -> XResult<()> {
        let (root, x, y) = if kind == MOTION { (self.root, clamp16(x), clamp16(y)) } else { (x11rb::NONE, 0, 0) };
        self.conn.xtest_fake_input(kind, detail, delay_ms, root, x, y, 0)?;
        Ok(())
    }

    /// Drains the events of this connection (MappingNotify marks the keymap stale; X errors are counted).
    pub fn drain_events(&mut self) -> u32 {
        let mut errors = 0;
        while let Ok(Some(event)) = self.conn.poll_for_event() {
            match event {
                x11rb::protocol::Event::MappingNotify(_) => self.keymap_dirty = true,
                x11rb::protocol::Event::Error(_) => errors += 1,
                _ => {}
            }
        }
        errors
    }

    pub fn refresh_keymap(&mut self) -> XResult<()> {
        self.keymap = read_keymap(&self.conn)?;
        for scratch in &self.scratch {
            self.keymap.set(scratch.keycode, &vec![scratch.keysym; self.keymap.per]);
        }
        let ours: Vec<u8> = self.scratch.iter().map(|s| s.keycode).collect();
        self.vacant = self.keymap.vacant().into_iter().filter(|kc| !ours.contains(kc)).collect();
        self.keymap_dirty = false;
        Ok(())
    }

    /// (active group, Caps Lock on) from the XKB state: one round trip per typing action, never per key.
    pub fn xkb_state(&self) -> (u8, bool) {
        match self.conn.xkb_get_state(xkb::ID::USE_CORE_KBD.into()).ok().and_then(|c| c.reply().ok()) {
            Some(state) => (u8::from(state.group), u16::from(state.locked_mods) & u16::from(xproto::ModMask::LOCK) != 0),
            None => (0, false),
        }
    }

    /// Binds `keysym` to a scratch keycode with the symbol in EVERY column (kept for the session, LRU).
    /// Returns (keycode, newly bound: the caller lets the clients see the MappingNotify).
    pub fn scratch_for(&mut self, shared: &Shared, keysym: u32) -> XResult<(u8, bool)> {
        self.use_counter += 1;
        if let Some(found) = self.scratch.iter_mut().find(|s| s.keysym == keysym) {
            found.used = self.use_counter;
            return Ok((found.keycode, false));
        }
        let keycode = if self.scratch.len() < SCRATCH_POOL && !self.vacant.is_empty() {
            self.vacant.remove(0)
        } else if let Some(oldest) = self.scratch.iter().enumerate().min_by_key(|(_, s)| s.used).map(|(i, _)| i) {
            self.scratch.remove(oldest).keycode
        } else {
            return Err("no vacant keycode for a character that is not on the layout".into());
        };
        let syms = vec![keysym; self.keymap.per];
        self.conn.change_keyboard_mapping(1, keycode, self.keymap.per as u8, &syms)?;
        self.keymap.set(keycode, &syms);
        self.scratch.push(Scratch { keycode, keysym, used: self.use_counter });
        self.publish_scratch(shared);
        Ok((keycode, true))
    }

    fn publish_scratch(&self, shared: &Shared) {
        for index in 0..crate::state::SCRATCH_SLOTS {
            match self.scratch.get(index) {
                Some(s) => shared.page.set_scratch(index, s.keycode, s.keysym),
                None => shared.page.clear_scratch(index),
            }
        }
    }

    /// Gives the scratch keycodes back (only where they still hold our keysym: another program may have reused
    /// them). Called at the end of the session.
    pub fn restore_scratch(&mut self, shared: &Shared) -> XResult<()> {
        if self.scratch.is_empty() {
            return Ok(());
        }
        let current = read_keymap(&self.conn)?;
        for scratch in self.scratch.drain(..) {
            if current.sym(scratch.keycode, 0) == scratch.keysym {
                let empty = vec![keymap::NO_SYMBOL; current.per];
                self.conn.change_keyboard_mapping(1, scratch.keycode, current.per as u8, &empty)?;
            }
        }
        self.publish_scratch(shared);
        sync(&self.conn)
    }
}

fn clamp16(value: i32) -> i16 {
    value.clamp(i16::MIN as i32, i16::MAX as i32) as i16
}

/// Releases everything the helper holds, on whichever connection it is given, in ONE round trip: the held page in
/// reverse press order, then every key and button the helper has ever pressed (the page's "touched" bits; releasing
/// one that is not down does nothing, docs/DESKD.md §7.3), then a round trip so the server has PROCESSED the
/// releases. With `sweep` (the delayed re-sweeps after a stop that could not wait for the action thread) the XTEST
/// devices' real state is read too, and anything still down on them is released. Returns how many were sent.
pub fn release_on(conn: &RustConnection, shared: &Shared, devices: Devices, sweep: bool) -> u32 {
    let mut sent = 0;
    let mut keys: Vec<u8> = Vec::new();
    let mut buttons: Vec<u8> = Vec::new();
    let mut release = |kind: u8, code: u8, sent: &mut u32| {
        let list = if kind == KEY_RELEASE { &mut keys } else { &mut buttons };
        if !list.contains(&code) && conn.xtest_fake_input(kind, code, 0, x11rb::NONE, 0, 0, 0).is_ok() {
            list.push(code);
            *sent += 1;
        }
    };
    for (slot, held) in shared.page.held() {
        release(if held.kind == KIND_KEY { KEY_RELEASE } else { BUTTON_RELEASE }, held.code, &mut sent);
        shared.page.remove(slot);
    }
    for keycode in shared.page.touched_keys() {
        release(KEY_RELEASE, keycode, &mut sent);
    }
    for button in shared.page.touched_buttons() {
        release(BUTTON_RELEASE, button, &mut sent);
    }
    if sweep {
        // the XTEST slaves' own state (never the owner's keyboard: another device); both asked before either answer
        let keyboard = (devices.xtest_keyboard != 0).then(|| conn.xinput_query_device_state(devices.xtest_keyboard as u8).ok()).flatten();
        let pointer = (devices.xtest_pointer != 0).then(|| conn.xinput_query_device_state(devices.xtest_pointer as u8).ok()).flatten();
        for state in [keyboard, pointer].into_iter().flatten().filter_map(|cookie| cookie.reply().ok()) {
            for class in state.classes {
                match class.data {
                    xinput::InputStateData::Key(k) => {
                        for keycode in 8u16..=255 {
                            if k.keys[(keycode / 8) as usize] & (1 << (keycode % 8)) != 0 {
                                release(KEY_RELEASE, keycode as u8, &mut sent);
                            }
                        }
                    }
                    xinput::InputStateData::Button(b) => {
                        for button in 1u16..(b.num_buttons as u16).min(32 * 8) {
                            let byte = b.buttons.get((button / 8) as usize).copied().unwrap_or(0);
                            if byte & (1 << (button % 8)) != 0 {
                                release(BUTTON_RELEASE, button as u8, &mut sent);
                            }
                        }
                    }
                    _ => {}
                }
            }
        }
    }
    let _ = conn.flush();
    let _ = sync(conn);
    sent
}

pub fn push_ledger(ledger: &std::sync::Mutex<Ledger>, kind: u8, detail: u32) {
    let kind = match kind {
        KEY_PRESS => Kind::KeyPress,
        KEY_RELEASE => Kind::KeyRelease,
        BUTTON_PRESS => Kind::ButtonPress,
        BUTTON_RELEASE => Kind::ButtonRelease,
        _ => Kind::Motion,
    };
    if let Ok(mut ledger) = ledger.lock() {
        ledger.push(kind, detail, 0, 0, now_ns());
    }
}

pub fn push_motion(ledger: &std::sync::Mutex<Ledger>, x: i32, y: i32) {
    if let Ok(mut ledger) = ledger.lock() {
        ledger.push(Kind::Motion, 0, x, y, now_ns());
    }
}
