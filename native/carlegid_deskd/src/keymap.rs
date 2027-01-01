//! The keyboard map cache and the character -> key resolution (pure logic, no X calls).
//!
//! The core map of an XKB server lists, per keycode, group 1 levels 1-2, group 2 levels 1-2, then group 1 levels
//! 3-4 and group 2 levels 3-4 (a one-group key is repeated in the group 2 columns). A character is looked up in
//! the ACTIVE group, levels 1-4 (none, Shift, AltGr, Shift+AltGr); one that is not on the layout is bound to a
//! vacant "scratch" keycode with its keysym in EVERY column, so neither Shift, Caps Lock nor the core case rule can
//! change it (an upper-case È stays È).

pub const NO_SYMBOL: u32 = 0;
pub const XK_RETURN: u32 = 0xff0d;
pub const XK_TAB: u32 = 0xff09;
pub const XK_ESCAPE: u32 = 0xff1b;
pub const XK_SHIFT_L: u32 = 0xffe1;
pub const XK_ISO_LEVEL3_SHIFT: u32 = 0xfe03;
pub const XK_MODE_SWITCH: u32 = 0xff7e;

/// Columns of levels 1-4 for groups 1 and 2.
const GROUP_COLUMNS: [[usize; 4]; 2] = [[0, 1, 4, 5], [2, 3, 6, 7]];

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct KeyPress {
    pub keycode: u8,
    pub shift: bool,
    pub level3: bool,
}

#[derive(Debug, Clone)]
pub struct Keymap {
    pub min: u8,
    pub per: usize,
    pub syms: Vec<u32>,
}

impl Keymap {
    pub fn new(min: u8, per: usize, syms: Vec<u32>) -> Self {
        Keymap { min, per: per.max(1), syms }
    }

    pub fn max(&self) -> u8 {
        (self.min as usize + self.syms.len() / self.per).saturating_sub(1).min(255) as u8
    }

    pub fn sym(&self, keycode: u8, column: usize) -> u32 {
        if keycode < self.min || column >= self.per {
            return NO_SYMBOL;
        }
        *self.syms.get((keycode - self.min) as usize * self.per + column).unwrap_or(&NO_SYMBOL)
    }

    pub fn set(&mut self, keycode: u8, keysyms: &[u32]) {
        if keycode < self.min {
            return;
        }
        let start = (keycode - self.min) as usize * self.per;
        for (column, sym) in keysyms.iter().take(self.per).enumerate() {
            if let Some(slot) = self.syms.get_mut(start + column) {
                *slot = *sym;
            }
        }
    }

    /// The first keycode producing `keysym` at level 1 of any column (modifier and function keys).
    pub fn keycode_of(&self, keysym: u32) -> Option<u8> {
        (self.min..=self.max()).find(|&kc| (0..self.per).any(|c| self.sym(kc, c) == keysym))
    }

    /// Where `keysym` is in the active group: fewest modifiers first, then the lowest keycode.
    pub fn find(&self, keysym: u32, group: u8, caps_lock: bool) -> Option<(u8, usize)> {
        let columns = GROUP_COLUMNS[(group as usize).min(1)];
        for (level, &column) in columns.iter().enumerate() {
            if column >= self.per {
                continue;
            }
            for keycode in self.min..=self.max() {
                if self.sym(keycode, column) == keysym {
                    // Caps Lock on an alphabetic pair inverts Shift: the other level gives this case
                    if caps_lock && level < 2 && is_case_pair(self.sym(keycode, columns[0]), self.sym(keycode, columns[1])) {
                        return Some((keycode, 1 - level));
                    }
                    return Some((keycode, level));
                }
            }
        }
        None
    }

    /// Keycodes with no symbol in any column (candidates for scratch bindings), highest first.
    pub fn vacant(&self) -> Vec<u8> {
        let mut found: Vec<u8> =
            (self.min.max(8)..=self.max()).filter(|&kc| (0..self.per).all(|c| self.sym(kc, c) == NO_SYMBOL)).collect();
        found.reverse();
        found
    }
}

/// Lower/upper case forms of one letter (Latin-1 and Unicode keysyms of letters with a simple case pair).
pub fn is_case_pair(lower: u32, upper: u32) -> bool {
    if lower == upper || lower == NO_SYMBOL || upper == NO_SYMBOL {
        return false;
    }
    match (keysym_char(lower), keysym_char(upper)) {
        (Some(l), Some(u)) => l.is_lowercase() && u.is_uppercase() && l.to_uppercase().eq(std::iter::once(u)),
        _ => false,
    }
}

/// The keysym of a printable character: Latin-1 directly, a few legacy keysyms, else the Unicode keysym.
pub fn char_keysym(c: char) -> u32 {
    let code = c as u32;
    match code {
        0x20..=0x7e | 0xa0..=0xff => code,
        0x20ac => 0x20ac, // EuroSign
        _ => 0x0100_0000 | code,
    }
}

/// Every keysym that may produce `c` on a layout (the legacy one first, then the Unicode one).
pub fn char_keysyms(c: char) -> Vec<u32> {
    let primary = char_keysym(c);
    let unicode = 0x0100_0000 | c as u32;
    if primary == unicode {
        vec![primary]
    } else {
        vec![primary, unicode]
    }
}

pub fn keysym_char(keysym: u32) -> Option<char> {
    match keysym {
        0x20..=0x7e | 0xa0..=0xff => char::from_u32(keysym),
        0x20ac => Some('€'),
        0x0100_0100..=0x0110_ffff => char::from_u32(keysym - 0x0100_0000),
        _ => None,
    }
}

/// The keysym of a key name in xdotool syntax ("ctrl", "Return", "a", "F5", "Page_Down", "0xff0d", "è").
pub fn key_name_keysym(name: &str) -> Option<u32> {
    let lower = name.to_ascii_lowercase();
    let named = match lower.as_str() {
        "ctrl" | "control" | "control_l" => 0xffe3,
        "control_r" => 0xffe4,
        "shift" | "shift_l" => 0xffe1,
        "shift_r" => 0xffe2,
        "alt" | "alt_l" => 0xffe9,
        "alt_r" => 0xffea,
        "super" | "super_l" | "meta" | "win" | "windows" => 0xffeb,
        "super_r" => 0xffec,
        "altgr" | "iso_level3_shift" => XK_ISO_LEVEL3_SHIFT,
        "return" | "enter" => XK_RETURN,
        "kp_enter" => 0xff8d,
        "escape" | "esc" => XK_ESCAPE,
        "tab" => XK_TAB,
        "backspace" => 0xff08,
        "delete" | "del" => 0xffff,
        "insert" => 0xff63,
        "home" => 0xff50,
        "end" => 0xff57,
        "left" => 0xff51,
        "up" => 0xff52,
        "right" => 0xff53,
        "down" => 0xff54,
        "prior" | "page_up" | "pageup" => 0xff55,
        "next" | "page_down" | "pagedown" => 0xff56,
        "space" => 0x20,
        "menu" => 0xff67,
        "print" => 0xff61,
        "caps_lock" => 0xffe5,
        "num_lock" => 0xff7f,
        "minus" => 0x2d,
        "plus" => 0x2b,
        "equal" => 0x3d,
        "comma" => 0x2c,
        "period" => 0x2e,
        "slash" => 0x2f,
        "backslash" => 0x5c,
        "semicolon" => 0x3b,
        "apostrophe" => 0x27,
        "grave" => 0x60,
        "bracketleft" => 0x5b,
        "bracketright" => 0x5d,
        _ => 0,
    };
    if named != 0 {
        return Some(named);
    }
    if let Some(number) = lower.strip_prefix('f').and_then(|n| n.parse::<u32>().ok()) {
        if (1..=35).contains(&number) {
            return Some(0xffbe + number - 1);
        }
    }
    if let Some(hex) = lower.strip_prefix("0x") {
        return u32::from_str_radix(hex, 16).ok().filter(|&v| v != 0);
    }
    let mut chars = name.chars();
    match (chars.next(), chars.next()) {
        (Some(c), None) if !c.is_control() => Some(char_keysym(c)),
        _ => None,
    }
}

/// Is this keysym a modifier key (held while the others are tapped)?
pub fn is_modifier(keysym: u32) -> bool {
    matches!(keysym, 0xffe1..=0xffee | XK_ISO_LEVEL3_SHIFT | XK_MODE_SWITCH)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A tiny Italian-like map: 8 columns, keycodes 8..=15.
    fn italian() -> Keymap {
        let rows: [[u32; 8]; 8] = [
            [0x61, 0x41, 0x61, 0x41, 0, 0, 0, 0],                                 // 8: a A
            [0x65, 0x45, 0x65, 0x45, 0x20ac, 0xa2, 0x20ac, 0xa2],                 // 9: e E € ¢
            [0xe8, 0xe9, 0xe8, 0xe9, 0x5b, 0x7b, 0x5b, 0x7b],                     // 10: è é [ {
            [0xf2, 0xe7, 0xf2, 0xe7, 0x40, 0, 0x40, 0],                           // 11: ò ç @
            [XK_SHIFT_L, 0, XK_SHIFT_L, 0, 0, 0, 0, 0],                           // 12: Shift_L
            [XK_ISO_LEVEL3_SHIFT, 0, XK_ISO_LEVEL3_SHIFT, 0, 0, 0, 0, 0],         // 13: AltGr
            [XK_RETURN, 0, XK_RETURN, 0, 0, 0, 0, 0],                             // 14: Return
            [0, 0, 0, 0, 0, 0, 0, 0],                                             // 15: vacant
        ];
        Keymap::new(8, 8, rows.iter().flatten().copied().collect())
    }

    #[test]
    fn levels_one_to_four_of_the_active_group() {
        let map = italian();
        assert_eq!(map.find(0x61, 0, false), Some((8, 0)));
        assert_eq!(map.find(0x41, 0, false), Some((8, 1)));
        assert_eq!(map.find(0x20ac, 0, false), Some((9, 2)));
        assert_eq!(map.find(0x7b, 0, false), Some((10, 3)));
        assert_eq!(map.find(0x40, 0, false), Some((11, 2)));
        assert_eq!(map.find(0xc8, 0, false), None); // È is not on the layout: a scratch keycode
    }

    #[test]
    fn caps_lock_inverts_shift_on_letters_only() {
        let map = italian();
        assert_eq!(map.find(0x61, 0, true), Some((8, 1)));
        assert_eq!(map.find(0xe8, 0, true), Some((10, 0))); // è / é is no case pair: unchanged
    }

    #[test]
    fn vacant_keycodes_and_modifiers() {
        let map = italian();
        assert_eq!(map.vacant(), vec![15]);
        assert_eq!(map.keycode_of(XK_SHIFT_L), Some(12));
        assert_eq!(map.keycode_of(XK_RETURN), Some(14));
    }

    #[test]
    fn characters_and_key_names() {
        assert_eq!(char_keysym('é'), 0xe9);
        assert_eq!(char_keysym('€'), 0x20ac);
        assert_eq!(char_keysym('ő'), 0x0100_0151);
        assert_eq!(char_keysyms('€'), vec![0x20ac, 0x0100_20ac]);
        assert_eq!(key_name_keysym("ctrl"), Some(0xffe3));
        assert_eq!(key_name_keysym("Return"), Some(XK_RETURN));
        assert_eq!(key_name_keysym("F5"), Some(0xffc2));
        assert_eq!(key_name_keysym("s"), Some(0x73));
        assert_eq!(key_name_keysym("0xff0d"), Some(XK_RETURN));
        assert_eq!(key_name_keysym("nonsense"), None);
        assert!(is_case_pair(0xe8, 0xc8));
        assert!(!is_case_pair(0xe8, 0xe9));
        assert_eq!(keysym_char(0x0100_0151), Some('ő'));
    }
}
