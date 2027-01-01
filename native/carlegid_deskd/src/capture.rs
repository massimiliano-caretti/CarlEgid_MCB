//! Capture: MIT-SHM straight into the engine's frame ring, and DAMAGE so an unchanged screen costs no grab.
//!
//! The engine created the frame memfd and mapped it; the helper hands a duplicate of that fd to the X server once
//! (ShmAttachFd, MIT-SHM 1.2), and every ShmGetImage writes the root window directly into a ring slot of it: no
//! copy in the helper, no RGBA swizzle (BGRX goes to the engine as it is). A slot the engine still holds (no
//! FRAME_DONE yet) is never overwritten. DAMAGE (bounding-box level) on the root tells what changed: when nothing
//! did since the last frame, the answer is UNCHANGED after one round trip, without touching the framebuffer.
//!
//! A capture may ask for a REGION of the screen (DESK-06's window / region / monitor scopes): only that rectangle is
//! read, written at the slot's start with its own stride, and UNCHANGED means nothing changed INSIDE it. A region
//! that is not wholly on the screen is refused (the engine clips first: a capture never grows past what it asked).
//! The round trip that collects DAMAGE is a GetGeometry of the root: a resolution change is seen on that same trip,
//! bumps the layout generation and is never answered with the old size (larger than the ring: refused).
//! At open, one discarded grab warms slot 0: the X server's first write into a fresh mapping of the ring pays a page
//! fault per 4 KiB page (about 4 ms for 1080p, measured), at start instead of on the first observation.

use std::collections::VecDeque;
use std::os::fd::OwnedFd;

use x11rb::connection::Connection;
use x11rb::protocol::damage::{self, ConnectionExt as _};
use x11rb::protocol::shm::ConnectionExt as _;
use x11rb::protocol::xfixes::ConnectionExt as _;
use x11rb::protocol::xproto::{self, ConnectionExt as _, Rectangle};
use x11rb::rust_connection::RustConnection;

use std::sync::atomic::{AtomicU32, Ordering};

use crate::x::{sync, XResult};

pub const FORMAT_BGRX: u8 = 1;
const OBSERVATIONS_KEPT: usize = 64;

pub struct Frame {
    pub slot: u8,
    pub seq: u32,
    pub width: u16,
    pub height: u16,
    pub stride: u32,
    pub offset: u64,
    pub layout_gen: u32,
    pub dirty: Rectangle,
    pub grab_us: u32,
    pub x: i16,
    pub y: i16,
}

pub enum Outcome {
    Frame(Frame),
    Unchanged(u32),
    Busy,
    Refused(String),
}

pub struct Capture {
    conn: RustConnection,
    root: u32,
    width: u16,
    height: u16,
    seg: u32,
    damage: u32,
    slot_size: u64,
    held_by_engine: Vec<bool>,
    ring: (u32, u32),
    seq: u32,
    last: Option<(u32, u32, Rectangle)>, // (seq, layout gen, the rectangle grabbed)
    dirty: Option<Rectangle>,
    observations: VecDeque<(u32, u32)>, // (observation id, layout generation)
}

impl Capture {
    /// None when the server lacks MIT-SHM 1.2, DAMAGE, a 32-bit visual, or the ring is too small for the screen.
    pub fn open(frames: &OwnedFd, ring: (u32, u32, u32)) -> XResult<Option<Capture>> {
        let (conn, screen) = x11rb::connect(None)?;
        let root_info = conn.setup().roots[screen].clone();
        let (ring_w, ring_h, slots) = ring;
        let bpp = conn.setup().pixmap_formats.iter().find(|f| f.depth == root_info.root_depth).map(|f| f.bits_per_pixel);
        if bpp != Some(32) || slots == 0 || (root_info.width_in_pixels as u32) > ring_w
            || (root_info.height_in_pixels as u32) > ring_h
        {
            return Ok(None);
        }
        let shm = conn.shm_query_version()?.reply()?;
        if (shm.major_version, shm.minor_version) < (1, 2) {
            return Ok(None);
        }
        conn.xfixes_query_version(5, 0)?.reply()?;
        conn.damage_query_version(1, 1)?.reply()?;
        let seg = conn.generate_id()?;
        let duplicate = rustix::io::fcntl_dupfd_cloexec(frames, 3)?;
        conn.shm_attach_fd(seg, duplicate, false)?;
        let damage = conn.generate_id()?;
        conn.damage_create(damage, root_info.root, damage::ReportLevel::BOUNDING_BOX)?;
        sync(&conn)?;
        // warm slot 0 (see the top): the grab is discarded, DAMAGE is untouched
        conn.shm_get_image(root_info.root, 0, 0, root_info.width_in_pixels, root_info.height_in_pixels, !0,
                           xproto::ImageFormat::Z_PIXMAP.into(), seg, 0)?
            .reply()?;
        let slot_size = ((ring_w as u64 * ring_h as u64 * 4) + 4095) & !4095;
        Ok(Some(Capture {
            conn,
            root: root_info.root,
            width: root_info.width_in_pixels,
            height: root_info.height_in_pixels,
            seg,
            damage,
            slot_size,
            held_by_engine: vec![false; slots as usize],
            ring: (ring_w, ring_h),
            seq: 0,
            last: None,
            dirty: None,
            observations: VecDeque::new(),
        }))
    }

    fn collect_damage(&mut self) {
        while let Ok(Some(event)) = self.conn.poll_for_event() {
            if let x11rb::protocol::Event::DamageNotify(notify) = event {
                self.dirty = Some(match self.dirty {
                    None => notify.area,
                    Some(old) => union(old, notify.area),
                });
            }
        }
    }

    /// One capture of `region` (None = the whole screen). `layout_gen` is the shared layout generation: bumped here
    /// when the screen's size changed since the last capture.
    pub fn capture(&mut self, force: bool, layout_gen: &AtomicU32, region: Option<Rectangle>) -> XResult<Outcome> {
        // one round trip: every damage event generated so far is now in our queue, and the screen's size is current
        let geometry = self.conn.get_geometry(self.root)?.reply()?;
        if (geometry.width, geometry.height) != (self.width, self.height) {
            self.width = geometry.width;
            self.height = geometry.height;
            self.last = None;
            self.dirty = None;
            layout_gen.fetch_add(1, Ordering::AcqRel);
        }
        let generation = layout_gen.load(Ordering::Acquire);
        if self.width as u32 > self.ring.0 || self.height as u32 > self.ring.1 {
            return Ok(Outcome::Refused(format!(
                "the screen ({}x{}) is larger than the frame ring ({}x{}): capture refused",
                self.width, self.height, self.ring.0, self.ring.1
            )));
        }
        self.collect_damage();
        let full = Rectangle { x: 0, y: 0, width: self.width, height: self.height };
        let rect = region.unwrap_or(full);
        if !inside(rect, full) {
            return Ok(Outcome::Refused(format!(
                "the region {}x{}+{}+{} is not wholly on the {}x{} screen: capture refused",
                rect.width, rect.height, rect.x, rect.y, self.width, self.height
            )));
        }
        if let Some((seq, last_generation, last_rect)) = self.last {
            let untouched = self.dirty.map_or(true, |dirty| intersection(dirty, rect).is_none());
            if !force && untouched && last_generation == generation && same(last_rect, rect) {
                return Ok(Outcome::Unchanged(seq));
            }
        }
        let Some(slot) = self.held_by_engine.iter().position(|held| !held) else {
            return Ok(Outcome::Busy);
        };
        let started = crate::state::now_ns();
        // clear the damage BEFORE the grab: a change during the grab damages again and is grabbed next time
        self.conn.damage_subtract(self.damage, x11rb::NONE, x11rb::NONE)?;
        let offset = slot as u64 * self.slot_size;
        self.conn
            .shm_get_image(self.root, rect.x, rect.y, rect.width, rect.height, !0,
                           xproto::ImageFormat::Z_PIXMAP.into(), self.seg, offset as u32)?
            .reply()?;
        let grab_us = ((crate::state::now_ns() - started) / 1000) as u32;
        let fresh = self.last.map_or(true, |(_, last_generation, last_rect)| {
            last_generation != generation || !same(last_rect, rect)
        });
        let dirty = if fresh { rect } else { self.dirty.and_then(|d| intersection(d, rect)).unwrap_or(rect) };
        // what changed outside this rectangle is kept (a later capture of it must not answer UNCHANGED)
        self.dirty = match self.dirty {
            Some(old) if !inside(old, rect) => Some(old),
            _ => None,
        };
        self.seq = self.seq.wrapping_add(1).max(1);
        self.held_by_engine[slot] = true;
        self.last = Some((self.seq, generation, rect));
        self.observations.push_back((self.seq, generation));
        if self.observations.len() > OBSERVATIONS_KEPT {
            self.observations.pop_front();
        }
        Ok(Outcome::Frame(Frame {
            slot: slot as u8,
            seq: self.seq,
            width: rect.width,
            height: rect.height,
            stride: rect.width as u32 * 4,
            offset,
            layout_gen: generation,
            dirty,
            grab_us,
            x: rect.x,
            y: rect.y,
        }))
    }

    pub fn done(&mut self, slot: u8) {
        if let Some(held) = self.held_by_engine.get_mut(slot as usize) {
            *held = false;
        }
    }

    /// Is a coordinate action stamped with this observation still valid (same screen layout)?
    pub fn observation_valid(&self, observation: u32, layout_gen: u32) -> bool {
        self.observations.iter().any(|&(id, generation)| id == observation && generation == layout_gen)
    }
}

fn same(a: Rectangle, b: Rectangle) -> bool {
    (a.x, a.y, a.width, a.height) == (b.x, b.y, b.width, b.height)
}

/// Is `inner` wholly inside `outer` (and not empty)?
fn inside(inner: Rectangle, outer: Rectangle) -> bool {
    inner.width > 0
        && inner.height > 0
        && inner.x >= outer.x
        && inner.y >= outer.y
        && inner.x as i32 + inner.width as i32 <= outer.x as i32 + outer.width as i32
        && inner.y as i32 + inner.height as i32 <= outer.y as i32 + outer.height as i32
}

fn intersection(a: Rectangle, b: Rectangle) -> Option<Rectangle> {
    let left = (a.x as i32).max(b.x as i32);
    let top = (a.y as i32).max(b.y as i32);
    let right = (a.x as i32 + a.width as i32).min(b.x as i32 + b.width as i32);
    let bottom = (a.y as i32 + a.height as i32).min(b.y as i32 + b.height as i32);
    (right > left && bottom > top).then(|| Rectangle {
        x: left as i16,
        y: top as i16,
        width: (right - left) as u16,
        height: (bottom - top) as u16,
    })
}

fn union(a: Rectangle, b: Rectangle) -> Rectangle {
    let left = a.x.min(b.x);
    let top = a.y.min(b.y);
    let right = (a.x as i32 + a.width as i32).max(b.x as i32 + b.width as i32);
    let bottom = (a.y as i32 + a.height as i32).max(b.y as i32 + b.height as i32);
    Rectangle { x: left, y: top, width: (right - left as i32) as u16, height: (bottom - top as i32) as u16 }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn damage_rectangles_merge_into_their_bounding_box() {
        let a = Rectangle { x: 10, y: 10, width: 5, height: 5 };
        let b = Rectangle { x: 0, y: 12, width: 4, height: 10 };
        let u = union(a, b);
        assert_eq!((u.x, u.y, u.width, u.height), (0, 10, 15, 12));
    }

    #[test]
    fn a_region_must_lie_wholly_on_the_screen() {
        let screen = Rectangle { x: 0, y: 0, width: 100, height: 50 };
        assert!(inside(Rectangle { x: 0, y: 0, width: 100, height: 50 }, screen));
        assert!(inside(Rectangle { x: 10, y: 10, width: 5, height: 5 }, screen));
        assert!(!inside(Rectangle { x: -1, y: 0, width: 5, height: 5 }, screen));
        assert!(!inside(Rectangle { x: 96, y: 0, width: 5, height: 5 }, screen));
        assert!(!inside(Rectangle { x: 0, y: 0, width: 0, height: 5 }, screen));
    }

    #[test]
    fn damage_outside_a_region_does_not_touch_it() {
        let region = Rectangle { x: 10, y: 10, width: 10, height: 10 };
        assert!(intersection(Rectangle { x: 30, y: 30, width: 5, height: 5 }, region).is_none());
        let hit = intersection(Rectangle { x: 15, y: 0, width: 20, height: 12 }, region).unwrap();
        assert_eq!((hit.x, hit.y, hit.width, hit.height), (15, 10, 5, 2));
    }
}
