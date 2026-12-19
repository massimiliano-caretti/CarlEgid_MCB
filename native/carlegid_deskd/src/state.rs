//! The state the helper's threads share, and the held page: the 4 KiB of shared memory (a memfd the engine
//! created) that lists every input the helper holds down and the scratch keysyms it bound, so the engine can undo all of it by itself when the helper hangs or dies
//! (engine/tools/desktop/deskd_release.py reads the same layout).
//!
//! Layout (little-endian, offsets in bytes):
//!   0 magic "CEDH" | 4 version | 8 token[32] | 40 helper pid | 44 flags | 48 xtest keyboard id
//!   52 xtest pointer id | 56 press counter | 64 held[64] (u64: kind | code << 8 | order << 32)
//!   576 scratch[16] (keycode u32, keysym u32, 16 bytes reserved) | 960 touched keys (256 bits)
//!   992 touched buttons (u32) | 996 ring width | 1000 ring height | 1004 ring slots | 1008 reserved
//! A held bit is written BEFORE the press is sent and cleared AFTER its release is flushed: the page may
//! over-report (harmless: releasing a key that is up does nothing) but never under-report.

use std::sync::atomic::{AtomicBool, AtomicU32, AtomicU64, Ordering};

pub const PAGE: usize = 4096;
pub const PAGE_MAGIC: [u8; 4] = *b"CEDH";
pub const PAGE_VERSION: u32 = 1;
pub const HELD_SLOTS: usize = 64;
pub const SCRATCH_SLOTS: usize = 16;
pub const KIND_KEY: u8 = 1;
pub const KIND_BUTTON: u8 = 2;
pub const FLAG_RUNNING: u32 = 2;

const OFF_PID: usize = 40;
const OFF_FLAGS: usize = 44;
const OFF_XTEST_KBD: usize = 48;
const OFF_XTEST_PTR: usize = 52;
const OFF_COUNTER: usize = 56;
const OFF_HELD: usize = 64;
const OFF_SCRATCH: usize = 576;
const OFF_TOUCHED_KEYS: usize = 960;
const OFF_TOUCHED_BUTTONS: usize = 992;
const OFF_RING_W: usize = 996;
const OFF_RING_H: usize = 1000;
const OFF_RING_SLOTS: usize = 1004;

pub fn now_ns() -> u64 {
    let ts = rustix::time::clock_gettime(rustix::time::ClockId::Monotonic);
    ts.tv_sec as u64 * 1_000_000_000 + ts.tv_nsec as u64
}

/// The held page, mapped from the engine's memfd (or a private buffer in tests).
pub struct HeldPage {
    base: *mut u8,
}

// The page is plain shared memory accessed only through atomics.
unsafe impl Send for HeldPage {}
unsafe impl Sync for HeldPage {}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Held {
    pub kind: u8,
    pub code: u8,
    pub order: u32,
}

impl HeldPage {
    /// # Safety
    /// `base` must point to PAGE writable bytes, 8-aligned, alive for the whole process.
    pub unsafe fn from_raw(base: *mut u8) -> Self {
        HeldPage { base }
    }

    fn u32_at(&self, offset: usize) -> &AtomicU32 {
        unsafe { &*(self.base.add(offset) as *const AtomicU32) }
    }
    fn u64_at(&self, offset: usize) -> &AtomicU64 {
        unsafe { &*(self.base.add(offset) as *const AtomicU64) }
    }

    pub fn valid(&self) -> bool {
        let magic = unsafe { std::slice::from_raw_parts(self.base, 4) };
        magic == PAGE_MAGIC && self.u32_at(4).load(Ordering::Acquire) == PAGE_VERSION
    }

    pub fn token(&self) -> [u8; 32] {
        let mut token = [0u8; 32];
        token.copy_from_slice(unsafe { std::slice::from_raw_parts(self.base.add(8), 32) });
        token
    }

    pub fn set_pid(&self, pid: u32) {
        self.u32_at(OFF_PID).store(pid, Ordering::Release);
    }
    pub fn set_devices(&self, keyboard: u16, pointer: u16) {
        self.u32_at(OFF_XTEST_KBD).store(keyboard as u32, Ordering::Release);
        self.u32_at(OFF_XTEST_PTR).store(pointer as u32, Ordering::Release);
    }
    pub fn set_flag(&self, flag: u32, on: bool) {
        if on {
            self.u32_at(OFF_FLAGS).fetch_or(flag, Ordering::AcqRel);
        } else {
            self.u32_at(OFF_FLAGS).fetch_and(!flag, Ordering::AcqRel);
        }
    }
    pub fn flags(&self) -> u32 {
        self.u32_at(OFF_FLAGS).load(Ordering::Acquire)
    }
    pub fn ring(&self) -> (u32, u32, u32) {
        (
            self.u32_at(OFF_RING_W).load(Ordering::Acquire),
            self.u32_at(OFF_RING_H).load(Ordering::Acquire),
            self.u32_at(OFF_RING_SLOTS).load(Ordering::Acquire),
        )
    }

    /// Marks an input as held BEFORE it is sent. Returns its slot (None: the table is full, the caller refuses).
    pub fn add(&self, kind: u8, code: u8) -> Option<usize> {
        let order = self.u32_at(OFF_COUNTER).fetch_add(1, Ordering::AcqRel).wrapping_add(1);
        let value = kind as u64 | (code as u64) << 8 | (order as u64) << 32;
        if kind == KIND_KEY {
            let word = OFF_TOUCHED_KEYS + (code as usize / 32) * 4;
            self.u32_at(word).fetch_or(1 << (code % 32), Ordering::AcqRel);
        } else if code < 32 {
            self.u32_at(OFF_TOUCHED_BUTTONS).fetch_or(1 << code, Ordering::AcqRel);
        }
        for slot in 0..HELD_SLOTS {
            if self
                .u64_at(OFF_HELD + slot * 8)
                .compare_exchange(0, value, Ordering::AcqRel, Ordering::Acquire)
                .is_ok()
            {
                return Some(slot);
            }
        }
        None
    }

    /// Clears a slot AFTER the release was flushed.
    pub fn remove(&self, slot: usize) {
        self.u64_at(OFF_HELD + slot * 8).store(0, Ordering::Release);
    }

    /// Every held input, the most recent press first (the release order).
    pub fn held(&self) -> Vec<(usize, Held)> {
        let mut found: Vec<(usize, Held)> = (0..HELD_SLOTS)
            .filter_map(|slot| {
                let value = self.u64_at(OFF_HELD + slot * 8).load(Ordering::Acquire);
                (value != 0).then(|| {
                    (slot, Held { kind: value as u8, code: (value >> 8) as u8, order: (value >> 32) as u32 })
                })
            })
            .collect();
        found.sort_by(|a, b| b.1.order.cmp(&a.1.order));
        found
    }

    pub fn holds_anything(&self) -> bool {
        (0..HELD_SLOTS).any(|slot| self.u64_at(OFF_HELD + slot * 8).load(Ordering::Acquire) != 0)
    }

    pub fn touched_keys(&self) -> Vec<u8> {
        (0..8)
            .flat_map(|word| {
                let bits = self.u32_at(OFF_TOUCHED_KEYS + word * 4).load(Ordering::Acquire);
                (0..32).filter(move |bit| bits & (1 << bit) != 0).map(move |bit| (word * 32 + bit) as u8)
            })
            .collect()
    }

    pub fn touched_buttons(&self) -> Vec<u8> {
        let bits = self.u32_at(OFF_TOUCHED_BUTTONS).load(Ordering::Acquire);
        (1..32).filter(|bit| bits & (1 << bit) != 0).map(|bit| bit as u8).collect()
    }

    pub fn set_scratch(&self, index: usize, keycode: u8, keysym: u32) {
        let at = OFF_SCRATCH + index * 24;
        self.u32_at(at + 4).store(keysym, Ordering::Release);
        self.u32_at(at).store(keycode as u32, Ordering::Release);
    }
    pub fn clear_scratch(&self, index: usize) {
        self.u32_at(OFF_SCRATCH + index * 24).store(0, Ordering::Release);
    }
}

/// What the helper's threads share. The epoch is the fence: STOP and a takeover bump it before anything else,
/// and every X write of an action checks that its epoch is still the current one.
pub struct Shared {
    pub epoch: AtomicU32,
    pub paused: AtomicBool,
    pub last_ping_ns: AtomicU64,
    pub layout_gen: AtomicU32,
    pub resweep: AtomicBool,
    /// A chord is held on purpose (keys with a hold): the server may autorepeat it, so a repeat-flagged press
    /// from our device is ours only then.
    pub chord_held: AtomicBool,
    pub stats_frames: AtomicU32,
    pub stats_unchanged: AtomicU32,
    pub stats_takeovers: AtomicU32,
    pub page: HeldPage,
}

impl Shared {
    pub fn new(page: HeldPage) -> Self {
        Shared {
            epoch: AtomicU32::new(1),
            paused: AtomicBool::new(false),
            last_ping_ns: AtomicU64::new(0),
            layout_gen: AtomicU32::new(1),
            resweep: AtomicBool::new(false),
            chord_held: AtomicBool::new(false),
            stats_frames: AtomicU32::new(0),
            stats_unchanged: AtomicU32::new(0),
            stats_takeovers: AtomicU32::new(0),
            page,
        }
    }

    pub fn epoch(&self) -> u32 {
        self.epoch.load(Ordering::Acquire)
    }

    /// The fence: from now on every action stamped with an older epoch is refused without touching X.
    pub fn bump_epoch(&self) -> u32 {
        self.epoch.fetch_add(1, Ordering::AcqRel).wrapping_add(1)
    }

    pub fn current(&self, epoch: u32) -> bool {
        self.epoch() == epoch
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn page() -> (Vec<u64>, HeldPage) {
        let mut memory = vec![0u64; PAGE / 8];
        let page = unsafe { HeldPage::from_raw(memory.as_mut_ptr() as *mut u8) };
        (memory, page)
    }

    #[test]
    fn held_inputs_come_back_most_recent_first() {
        let (_memory, page) = page();
        let shift = page.add(KIND_KEY, 50).unwrap();
        let key = page.add(KIND_KEY, 38).unwrap();
        let button = page.add(KIND_BUTTON, 1).unwrap();
        let held: Vec<u8> = page.held().iter().map(|(_, h)| h.code).collect();
        assert_eq!(held, vec![1, 38, 50]);
        page.remove(key);
        page.remove(button);
        assert_eq!(page.held().len(), 1);
        page.remove(shift);
        assert!(!page.holds_anything());
        assert_eq!(page.touched_keys(), vec![38, 50]);
    }

    #[test]
    fn a_full_table_refuses_instead_of_forgetting() {
        let (_memory, page) = page();
        for code in 0..HELD_SLOTS {
            assert!(page.add(KIND_KEY, code as u8).is_some());
        }
        assert!(page.add(KIND_KEY, 200).is_none());
    }
}
