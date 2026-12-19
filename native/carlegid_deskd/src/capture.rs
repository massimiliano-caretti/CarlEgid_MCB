//! Capture: MIT-SHM straight into the engine's frame ring, and DAMAGE so an unchanged screen costs no grab.
//!
//! The engine created the frame memfd and mapped it; the helper hands a duplicate of that fd to the X server once
//! (ShmAttachFd, MIT-SHM 1.2), and every ShmGetImage writes the root window directly into a ring slot of it: no
//! copy in the helper, no RGBA swizzle (BGRX goes to the engine as it is). A slot the engine still holds (no
//! FRAME_DONE yet) is never overwritten. DAMAGE (bounding-box level) on the root tells what changed: when nothing
//! did since the last frame, the answer is UNCHANGED after one round trip, without touching the framebuffer.

use std::collections::VecDeque;
use std::os::fd::OwnedFd;

use x11rb::connection::Connection;
use x11rb::protocol::damage::{self, ConnectionExt as _};
use x11rb::protocol::shm::ConnectionExt as _;
use x11rb::protocol::xfixes::ConnectionExt as _;
use x11rb::protocol::xproto::{self, Rectangle};
use x11rb::rust_connection::RustConnection;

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
}

pub enum Outcome {
    Frame(Frame),
    Unchanged(u32),
    Busy,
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
    seq: u32,
    last: Option<(u32, u32)>, // (seq, layout gen)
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

    pub fn capture(&mut self, force: bool, layout_gen: u32) -> XResult<Outcome> {
        sync(&self.conn)?; // every damage event generated so far is now in our queue
        self.collect_damage();
        if let Some((seq, generation)) = self.last {
            if !force && self.dirty.is_none() && generation == layout_gen {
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
            .shm_get_image(self.root, 0, 0, self.width, self.height, !0, xproto::ImageFormat::Z_PIXMAP.into(), self.seg,
                           offset as u32)?
            .reply()?;
        let grab_us = ((crate::state::now_ns() - started) / 1000) as u32;
        let full = Rectangle { x: 0, y: 0, width: self.width, height: self.height };
        let dirty = if self.last.is_none() { full } else { self.dirty.unwrap_or(full) };
        self.dirty = None;
        self.seq = self.seq.wrapping_add(1).max(1);
        self.held_by_engine[slot] = true;
        self.last = Some((self.seq, layout_gen));
        self.observations.push_back((self.seq, layout_gen));
        if self.observations.len() > OBSERVATIONS_KEPT {
            self.observations.pop_front();
        }
        Ok(Outcome::Frame(Frame {
            slot: slot as u8,
            seq: self.seq,
            width: self.width,
            height: self.height,
            stride: self.width as u32 * 4,
            offset,
            layout_gen,
            dirty,
            grab_us,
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
}
