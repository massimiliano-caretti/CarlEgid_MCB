//! The echo ledger: every press and motion the helper sends through XTest, in order, so the takeover monitor can
//! tell its own events (they come back as XI2 raw events of the XTEST device) from anyone else's input on that
//! device (xdotool, x11vnc, another agent): a press of our XTEST device that is not the NEXT entry is foreign.
//!
//! Matching is strictly by ORDER, not by a time window: the X server delivers one connection's events in the order
//! they were sent, even when it lags far behind a long typing, so a slow server never turns our own events into a
//! false takeover. A foreign press identical to our next entry takes that entry, and then our own echo no longer
//! matches: the takeover is seen one event later, never missed. Releases are not recorded (a release is harmless
//! and the emergency release path writes on a second connection, whose order is not ours to rely on). Motions to
//! the pointer's current place produce no raw event, so pending motions may be skipped by a later press.
//! An entry is pushed BEFORE its request is flushed; entries older than EXPIRY are dropped; RESUME clears it.

use std::collections::VecDeque;

pub const EXPIRY_NS: u64 = 2_000_000_000;
const CAPACITY: usize = 8192;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    KeyPress,
    KeyRelease,
    ButtonPress,
    ButtonRelease,
    Motion,
}

#[derive(Debug, Clone, Copy)]
struct Entry {
    kind: Kind,
    detail: u32,
    x: i32,
    y: i32,
    sent_ns: u64,
}

#[derive(Default)]
pub struct Ledger {
    entries: VecDeque<Entry>,
}

impl Ledger {
    pub fn push(&mut self, kind: Kind, detail: u32, x: i32, y: i32, now: u64) {
        if matches!(kind, Kind::KeyRelease | Kind::ButtonRelease) {
            return;
        }
        if self.entries.len() >= CAPACITY {
            self.entries.pop_front();
        }
        self.entries.push_back(Entry { kind, detail, x, y, sent_ns: now });
    }

    /// Is this raw event (a press or a motion of our XTEST device) the next one we sent?
    pub fn matches(&mut self, kind: Kind, detail: u32, position: Option<(i32, i32)>, now: u64) -> bool {
        while let Some(front) = self.entries.front() {
            if now.saturating_sub(front.sent_ns) > EXPIRY_NS {
                self.entries.pop_front();
            } else {
                break;
            }
        }
        let mut found = None;
        for (index, entry) in self.entries.iter().enumerate() {
            if kind == Kind::Motion {
                if entry.kind != Kind::Motion {
                    break; // a motion cannot come back after a later press
                }
                let near = match position {
                    Some((x, y)) => (entry.x - x).abs() <= 1 && (entry.y - y).abs() <= 1,
                    None => true,
                };
                if near {
                    found = Some(index);
                    break;
                }
            } else if entry.kind != Kind::Motion {
                if entry.kind == kind && entry.detail == detail {
                    found = Some(index);
                }
                break; // only the next press can be this one
            }
        }
        match found {
            Some(index) => {
                self.entries.drain(..=index);
                true
            }
            None => false,
        }
    }

    /// The pending entries for a trace line: [kind, detail, x, y, µs since sent], oldest first.
    pub fn describe(&self, now: u64) -> String {
        let items: Vec<String> = self.entries.iter()
            .map(|e| format!("[\"{:?}\",{},{},{},{}]", e.kind, e.detail, e.x, e.y, now.saturating_sub(e.sent_ns) / 1000))
            .collect();
        items.join(",")
    }

    pub fn clear(&mut self) {
        self.entries.clear();
    }

    pub fn len(&self) -> usize {
        self.entries.len()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn our_events_match_in_order_even_when_late() {
        let mut ledger = Ledger::default();
        ledger.push(Kind::KeyPress, 38, 0, 0, 0);
        ledger.push(Kind::KeyRelease, 38, 0, 0, 0);
        ledger.push(Kind::KeyPress, 39, 0, 0, 0);
        assert_eq!(ledger.len(), 2); // releases are not recorded
        assert!(ledger.matches(Kind::KeyPress, 38, None, 1_500_000_000));
        assert!(ledger.matches(Kind::KeyPress, 39, None, 1_500_000_000));
        assert_eq!(ledger.len(), 0);
    }

    #[test]
    fn a_foreign_event_on_our_device_matches_nothing() {
        let mut ledger = Ledger::default();
        ledger.push(Kind::KeyPress, 38, 0, 0, 0);
        ledger.push(Kind::KeyPress, 52, 0, 0, 0);
        assert!(!ledger.matches(Kind::KeyPress, 52, None, 10)); // not the next one: foreign
        assert!(!ledger.matches(Kind::ButtonPress, 1, None, 10));
        assert!(ledger.matches(Kind::KeyPress, 38, None, 10));
        assert!(ledger.matches(Kind::KeyPress, 52, None, 10));
        assert!(!ledger.matches(Kind::KeyPress, 52, None, 10)); // consumed: a second one is not ours
    }

    #[test]
    fn a_foreign_twin_of_our_next_press_is_caught_by_our_own_echo() {
        let mut ledger = Ledger::default();
        ledger.push(Kind::KeyPress, 50, 0, 0, 0);
        assert!(ledger.matches(Kind::KeyPress, 50, None, 10)); // the foreign twin takes our entry
        assert!(!ledger.matches(Kind::KeyPress, 50, None, 11)); // our echo is then foreign: seen, one event late
    }

    #[test]
    fn motions_without_an_echo_are_skipped_by_a_press_only() {
        let mut ledger = Ledger::default();
        ledger.push(Kind::Motion, 0, 100, 200, 0);
        ledger.push(Kind::ButtonPress, 1, 0, 0, 0);
        ledger.push(Kind::Motion, 0, 300, 200, 0);
        assert!(!ledger.matches(Kind::Motion, 0, Some((300, 200)), 10)); // not before the press
        assert!(ledger.matches(Kind::ButtonPress, 1, None, 10)); // the first motion made no event
        assert!(ledger.matches(Kind::Motion, 0, Some((299, 201)), 10));
        assert_eq!(ledger.len(), 0);
    }

    #[test]
    fn motion_matches_by_position_and_entries_expire() {
        let mut ledger = Ledger::default();
        ledger.push(Kind::Motion, 0, 100, 200, 0);
        assert!(!ledger.matches(Kind::Motion, 0, Some((140, 200)), 10));
        assert!(ledger.matches(Kind::Motion, 0, Some((101, 199)), 10));
        ledger.push(Kind::KeyPress, 38, 0, 0, 0);
        assert!(!ledger.matches(Kind::KeyPress, 38, None, EXPIRY_NS + 1));
    }
}
