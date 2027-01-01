//! The chat archive's BM25 tokens (engine/agents/virtual_context/index.py tokenize_reference) of a text whose every
//! character is below U+0100, one byte per character (Latin-1: English, Italian and the other Western European
//! languages, and most code). Python's own rules arrive as tables computed by the adapter
//! (engine/agents/virtual_context/native_tokens.py) from Python itself: which bytes `\w` and `\d` match (the `re`
//! module's Unicode rules) and each byte's `str.lower()`; this file decides no Unicode property. A text with a letter
//! or digit beyond Latin-1 never comes here (the adapter keeps the Python tokenizer); the other characters beyond it
//! only separate words and paths, and arrive as "?", which does the same.
//!
//! The order is the reference's: every path match of the text first, then every word's tokens.
//!   PATHLIKE  `[\w.-]+(?:/[\w.-]+)+|[\w-]+\.[A-Za-z]{1,5}\b`, run only inside the runs of `[\w./-]` that hold "/" or a
//!             "." followed by something (no match can lie elsewhere); giving back characters can never make it match
//!             (index.py PATHLIKE_FAST), so each alternative is one forward scan
//!   WORD      `[A-Za-z_][A-Za-z0-9_]*|\d+(?:\.\d+)*`, lowered; dropped when a stopword or shorter than 2; a word with
//!             "_" or not all lower case also gives its parts (CAMEL `[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+` of
//!             each "_" piece) when there are at least two, the parts longer than 1 and not stopwords

use std::collections::HashSet;

pub const WORD: u8 = 1; // classes[byte] & WORD: `\w` matches it
pub const DIGIT: u8 = 2; // classes[byte] & DIGIT: `\d` matches it

pub struct Rules<'a> {
    pub classes: &'a [u8], // 256 entries
    pub lower: &'a [u8],   // 256 entries: chr(byte).lower(), one Latin-1 character each
    pub stopwords: HashSet<&'a [u8]>,
}

impl Rules<'_> {
    fn word(&self, byte: u8) -> bool {
        self.classes[byte as usize] & WORD != 0
    }

    fn digit(&self, byte: u8) -> bool {
        self.classes[byte as usize] & DIGIT != 0
    }

    fn run(&self, byte: u8) -> bool {
        self.word(byte) || byte == b'.' || byte == b'/' || byte == b'-'
    }

    fn segment(&self, byte: u8) -> bool {
        self.word(byte) || byte == b'.' || byte == b'-' // [\w.-]
    }

    fn stem(&self, byte: u8) -> bool {
        self.word(byte) || byte == b'-' // [\w-]
    }

    fn lowered(&self, bytes: &[u8]) -> Vec<u8> {
        bytes.iter().map(|&byte| self.lower[byte as usize]).collect()
    }
}

fn emit(out: &mut Vec<u8>, token: &[u8]) {
    if !out.is_empty() {
        out.push(b'\n');
    }
    out.extend_from_slice(token);
}

/// The tokens joined by "\n" (no token holds one: none of its characters is a newline).
pub fn tokenize(text: &[u8], rules: &Rules) -> Vec<u8> {
    let mut out = Vec::with_capacity(text.len());
    let mut at = 0;
    while at < text.len() {
        if !rules.run(text[at]) {
            at += 1;
            continue;
        }
        let start = at;
        while at < text.len() && rules.run(text[at]) {
            at += 1;
        }
        let run = &text[start..at];
        let inner_dot = run.windows(2).any(|pair| pair[0] == b'.' && pair[1] != b'.');
        if inner_dot || run.contains(&b'/') {
            paths(run, rules, &mut out);
        }
    }
    words(text, rules, &mut out);
    out
}

/// PATHLIKE's matches in one run (its end is a non-word neighbour, as in the text: the final \b sees the same).
fn paths(run: &[u8], rules: &Rules, out: &mut Vec<u8>) {
    let n = run.len();
    let mut at = 0;
    while at < n {
        // [\w.-]+(?:/[\w.-]+)+
        let mut end = at;
        while end < n && rules.segment(run[end]) {
            end += 1;
        }
        if end > at {
            let mut parts = 0;
            while end + 1 < n && run[end] == b'/' && rules.segment(run[end + 1]) {
                end += 1;
                while end < n && rules.segment(run[end]) {
                    end += 1;
                }
                parts += 1;
            }
            if parts > 0 {
                emit(out, &rules.lowered(&run[at..end]));
                at = end;
                continue;
            }
        }
        // [\w-]+\.[A-Za-z]{1,5}\b
        let mut dot = at;
        while dot < n && rules.stem(run[dot]) {
            dot += 1;
        }
        if dot > at && dot < n && run[dot] == b'.' {
            let mut end = dot + 1;
            while end < n && end - dot <= 5 && run[end].is_ascii_alphabetic() {
                end += 1;
            }
            if end > dot + 1 && (end == n || !rules.word(run[end])) {
                emit(out, &rules.lowered(&run[at..end]));
                at = end;
                continue;
            }
        }
        at += 1;
    }
}

/// WORD's matches of the whole text, each expanded.
fn words(text: &[u8], rules: &Rules, out: &mut Vec<u8>) {
    let n = text.len();
    let mut at = 0;
    while at < n {
        let byte = text[at];
        let start = at;
        if byte.is_ascii_alphabetic() || byte == b'_' {
            at += 1;
            while at < n && (text[at].is_ascii_alphanumeric() || text[at] == b'_') {
                at += 1;
            }
        } else if rules.digit(byte) {
            while at < n && rules.digit(text[at]) {
                at += 1;
            }
            while at + 1 < n && text[at] == b'.' && rules.digit(text[at + 1]) {
                at += 1;
                while at < n && rules.digit(text[at]) {
                    at += 1;
                }
            }
        } else {
            at += 1;
            continue;
        }
        expand(&text[start..at], rules, out);
    }
}

fn expand(word: &[u8], rules: &Rules, out: &mut Vec<u8>) {
    let lowered = rules.lowered(word);
    if lowered.len() < 2 || rules.stopwords.contains(lowered.as_slice()) {
        return;
    }
    emit(out, &lowered);
    // str.islower(): a cased character and no upper case one (a WORD match is ASCII letters, digits, "_" and ".")
    let is_lower = word.iter().any(u8::is_ascii_lowercase) && !word.iter().any(u8::is_ascii_uppercase);
    if !word.contains(&b'_') && is_lower {
        return;
    }
    let mut parts: Vec<&[u8]> = Vec::new();
    for piece in word.split(|&byte| byte == b'_') {
        camel(piece, rules, &mut parts);
    }
    if parts.len() > 1 {
        for part in parts {
            let part = rules.lowered(part);
            if part.len() > 1 && !rules.stopwords.contains(part.as_slice()) {
                emit(out, &part);
            }
        }
    }
}

/// CAMEL.findall(piece): `[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+`.
fn camel<'a>(piece: &'a [u8], rules: &Rules, parts: &mut Vec<&'a [u8]>) {
    let n = piece.len();
    let mut at = 0;
    while at < n {
        let byte = piece[at];
        let mut end = at;
        if byte.is_ascii_uppercase() {
            while end < n && piece[end].is_ascii_uppercase() {
                end += 1;
            }
            if end - at >= 2 && end < n && piece[end].is_ascii_lowercase() {
                end -= 1; // [A-Z]+ gives its last capital back to the look-ahead
            } else if end - at == 1 && end < n && piece[end].is_ascii_lowercase() {
                while end < n && piece[end].is_ascii_lowercase() {
                    end += 1;
                }
            }
        } else if byte.is_ascii_lowercase() {
            while end < n && piece[end].is_ascii_lowercase() {
                end += 1;
            }
        } else if rules.digit(byte) {
            while end < n && rules.digit(piece[end]) {
                end += 1;
            }
        } else {
            at += 1;
            continue;
        }
        parts.push(&piece[at..end]);
        at = end;
    }
}
