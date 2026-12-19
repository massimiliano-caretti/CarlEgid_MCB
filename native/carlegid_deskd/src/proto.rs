//! The wire protocol between the engine and the helper (mirrored by engine/tools/desktop/deskd_proto.py).
//!
//! Two SOCK_SEQPACKET socketpairs inherited from the engine: `ctl` (HELLO, PING/PONG, STOP, RESUME, SHUTDOWN and
//! the helper's notices) and `act` (actions, captures and their replies). The kernel keeps message boundaries, so
//! every message is one datagram: a 16-byte little-endian header, then a small fixed body and at most one UTF-8
//! string. Pixels never travel in a message (they are in the shared frame memory).

pub const MAGIC: [u8; 2] = *b"CE";
pub const PROTO_MAJOR: u8 = 1;
pub const PROTO_MINOR: u16 = 0;
pub const HEADER_LEN: usize = 16;
pub const CTL_MAX: usize = 256;
pub const ACT_MAX: usize = 65536;

// ctl, engine -> helper
pub const PING: u8 = 0x01;
pub const STOP: u8 = 0x02;
pub const RESUME: u8 = 0x04;
pub const SHUTDOWN: u8 = 0x05;
// ctl, helper -> engine
pub const HELLO: u8 = 0x81;
pub const PONG: u8 = 0x82;
pub const STOP_ACK: u8 = 0x83;
pub const TAKEOVER: u8 = 0x84;
pub const BYE: u8 = 0x85;
pub const RESUMED: u8 = 0x86;
pub const DEADMAN: u8 = 0x87;
// act, engine -> helper
pub const MOVE: u8 = 0x10;
pub const CLICK: u8 = 0x11;
pub const TYPE: u8 = 0x12;
pub const KEYS: u8 = 0x13;
pub const DRAG: u8 = 0x14;
pub const SCROLL: u8 = 0x15;
pub const CAPTURE: u8 = 0x16;
pub const FRAME_DONE: u8 = 0x17;
pub const STATE: u8 = 0x18;
// act, helper -> engine
pub const DONE: u8 = 0x90;
pub const FRAME: u8 = 0x91;
pub const UNCHANGED: u8 = 0x92;
pub const STATE_REPLY: u8 = 0x93;

// DONE status codes
pub const OK: u8 = 0;
pub const STALE_EPOCH: u8 = 1;
pub const STOPPED: u8 = 2;
pub const DRIFT: u8 = 3;
pub const BAD_REQUEST: u8 = 4;
pub const X_ERROR: u8 = 5;
pub const UNSUPPORTED: u8 = 6;
pub const PAUSED: u8 = 7;
pub const STALE_OBSERVATION: u8 = 8;
pub const BUSY: u8 = 9;

// TAKEOVER kinds
pub const TK_KEY: u8 = 1;
pub const TK_BUTTON: u8 = 2;
pub const TK_MOTION: u8 = 3;
pub const TK_ESCAPE: u8 = 4;
pub const TK_FOREIGN_XTEST: u8 = 5;

// HELLO capability bits
pub const CAP_XTEST: u32 = 1 << 0;
pub const CAP_XI2: u32 = 1 << 1;
pub const CAP_SHM: u32 = 1 << 2;
pub const CAP_DAMAGE: u32 = 1 << 3;
pub const CAP_RANDR: u32 = 1 << 4;
pub const CAP_XKB: u32 = 1 << 5;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Header {
    pub kind: u8,
    pub flags: u16,
    pub seq: u32,
    pub epoch: u32,
}

impl Header {
    pub fn new(kind: u8, seq: u32, epoch: u32) -> Self {
        Header { kind, flags: 0, seq, epoch }
    }

    pub fn encode(&self, out: &mut Vec<u8>) {
        out.extend_from_slice(&MAGIC);
        out.push(PROTO_MAJOR);
        out.push(self.kind);
        out.extend_from_slice(&self.flags.to_le_bytes());
        out.extend_from_slice(&0u16.to_le_bytes());
        out.extend_from_slice(&self.seq.to_le_bytes());
        out.extend_from_slice(&self.epoch.to_le_bytes());
    }

    /// The header and the body of one datagram; None when it is not ours (magic, major, length).
    pub fn decode(data: &[u8]) -> Option<(Header, &[u8])> {
        if data.len() < HEADER_LEN || data[0..2] != MAGIC || data[2] != PROTO_MAJOR {
            return None;
        }
        let header = Header {
            kind: data[3],
            flags: u16::from_le_bytes([data[4], data[5]]),
            seq: u32::from_le_bytes([data[8], data[9], data[10], data[11]]),
            epoch: u32::from_le_bytes([data[12], data[13], data[14], data[15]]),
        };
        Some((header, &data[HEADER_LEN..]))
    }
}

/// A bounded little-endian reader of a body: every read past the end is an error, never a panic.
pub struct Reader<'a> {
    data: &'a [u8],
    at: usize,
}

impl<'a> Reader<'a> {
    pub fn new(data: &'a [u8]) -> Self {
        Reader { data, at: 0 }
    }

    fn take(&mut self, n: usize) -> Option<&'a [u8]> {
        let end = self.at.checked_add(n)?;
        let part = self.data.get(self.at..end)?;
        self.at = end;
        Some(part)
    }

    pub fn u8(&mut self) -> Option<u8> {
        self.take(1).map(|b| b[0])
    }
    pub fn u16(&mut self) -> Option<u16> {
        self.take(2).map(|b| u16::from_le_bytes([b[0], b[1]]))
    }
    pub fn i16(&mut self) -> Option<i16> {
        self.take(2).map(|b| i16::from_le_bytes([b[0], b[1]]))
    }
    pub fn u32(&mut self) -> Option<u32> {
        self.take(4).map(|b| u32::from_le_bytes([b[0], b[1], b[2], b[3]]))
    }
    pub fn i32(&mut self) -> Option<i32> {
        self.take(4).map(|b| i32::from_le_bytes([b[0], b[1], b[2], b[3]]))
    }
    /// The rest of the body as UTF-8 (the one string a message may carry).
    pub fn text(&mut self) -> Option<&'a str> {
        let rest = self.data.get(self.at..)?;
        self.at = self.data.len();
        std::str::from_utf8(rest).ok()
    }
}

/// A body under construction.
pub struct Writer {
    pub buf: Vec<u8>,
}

impl Writer {
    pub fn new(kind: u8, seq: u32, epoch: u32) -> Self {
        let mut buf = Vec::with_capacity(64);
        Header::new(kind, seq, epoch).encode(&mut buf);
        Writer { buf }
    }
    pub fn u8(mut self, v: u8) -> Self {
        self.buf.push(v);
        self
    }
    pub fn u16(mut self, v: u16) -> Self {
        self.buf.extend_from_slice(&v.to_le_bytes());
        self
    }
    pub fn i16(mut self, v: i16) -> Self {
        self.buf.extend_from_slice(&v.to_le_bytes());
        self
    }
    pub fn u32(mut self, v: u32) -> Self {
        self.buf.extend_from_slice(&v.to_le_bytes());
        self
    }
    pub fn u64(mut self, v: u64) -> Self {
        self.buf.extend_from_slice(&v.to_le_bytes());
        self
    }
    pub fn bytes(mut self, v: &[u8]) -> Self {
        self.buf.extend_from_slice(v);
        self
    }
}

/// DONE {status u8, pad u8, count u16, detail u32, server_time u32, mono_ns u64} + optional text.
pub fn done(seq: u32, epoch: u32, status: u8, count: u16, detail: u32, server_time: u32, text: &str) -> Vec<u8> {
    let mut text = text.as_bytes();
    if text.len() > 200 {
        text = &text[..200];
    }
    Writer::new(DONE, seq, epoch)
        .u8(status)
        .u8(0)
        .u16(count)
        .u32(detail)
        .u32(server_time)
        .u64(crate::state::now_ns())
        .bytes(text)
        .buf
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn header_round_trip() {
        let mut out = Vec::new();
        Header { kind: TYPE, flags: 3, seq: 77, epoch: 9 }.encode(&mut out);
        out.extend_from_slice(b"body");
        let (header, body) = Header::decode(&out).unwrap();
        assert_eq!(header, Header { kind: TYPE, flags: 3, seq: 77, epoch: 9 });
        assert_eq!(body, b"body");
        assert_eq!(out.len(), HEADER_LEN + 4);
    }

    #[test]
    fn foreign_or_short_datagrams_are_refused() {
        assert!(Header::decode(b"CE").is_none());
        let mut out = Vec::new();
        Header::new(PING, 1, 1).encode(&mut out);
        let mut wrong = out.clone();
        wrong[0] = b'X';
        assert!(Header::decode(&wrong).is_none());
        let mut major = out.clone();
        major[2] = PROTO_MAJOR + 1;
        assert!(Header::decode(&major).is_none());
    }

    #[test]
    fn reader_never_reads_past_the_end() {
        let mut reader = Reader::new(&[1, 0, 2]);
        assert_eq!(reader.u16(), Some(1));
        assert_eq!(reader.u16(), None);
        assert_eq!(reader.u8(), Some(2));
        assert_eq!(reader.u8(), None);
        assert_eq!(Reader::new(&[0xff, 0xfe]).text(), None);
    }

    #[test]
    fn fuzz_decoding_never_panics() {
        // a deterministic pseudo-random walk over short datagrams (no rand crate)
        let mut state: u64 = 0x9e3779b97f4a7c15;
        for _ in 0..20000 {
            state ^= state << 13;
            state ^= state >> 7;
            state ^= state << 17;
            let len = (state % 40) as usize;
            let mut data: Vec<u8> = (0..len).map(|i| (state >> (i % 56)) as u8).collect();
            if len >= 3 && state % 3 == 0 {
                data[0] = b'C';
                data[1] = b'E';
                data[2] = PROTO_MAJOR;
            }
            if let Some((_, body)) = Header::decode(&data) {
                let mut reader = Reader::new(body);
                let _ = (reader.u32(), reader.i16(), reader.text());
            }
        }
    }
}
