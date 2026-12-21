//! The echo guard's two comparisons (engine/agents/loop/echo_guard.py): the LCS upper bound and difflib's exact
//! matching-block count. Both work on code points, like Python's str.

use std::collections::HashMap;

/// A code point gets its own bit mask (one word per 64 characters of the longer text) only when it occurs at least
/// once per DENSE_SHARE words: at most 64 * DENSE_SHARE such masks, so their memory is bounded by
/// 8 * DENSE_SHARE bytes per character whatever the text (many distinct code points cannot exhaust memory). Rarer code
/// points set their few bits in a scratch mask for the step and clear them after.
const DENSE_SHARE: usize = 4;

/// Length of the longest common subsequence: Allison-Dix / Hyyro bit-parallel, the bits over the longer text, one
/// multi-word step per character of the shorter (the same algorithm as the Python reference, so the same number).
pub fn lcs_length(a: &[u32], b: &[u32]) -> usize {
    let (long, short) = if a.len() >= b.len() { (a, b) } else { (b, a) };
    let n = long.len();
    if n == 0 || short.is_empty() {
        return 0;
    }
    let words = n.div_ceil(64);
    let mut positions: HashMap<u32, Vec<u32>> = HashMap::new();
    for (index, &point) in long.iter().enumerate() {
        positions.entry(point).or_default().push(index as u32);
    }
    let mut dense: HashMap<u32, Vec<u64>> = HashMap::new();
    for (&point, found) in &positions {
        if found.len() * DENSE_SHARE >= words {
            let mut mask = vec![0u64; words];
            for &index in found {
                mask[index as usize / 64] |= 1 << (index % 64);
            }
            dense.insert(point, mask);
        }
    }
    let mut row = vec![u64::MAX; words];
    let mut scratch = vec![0u64; words];
    for point in short {
        if let Some(mask) = dense.get(point) {
            step(&mut row, mask);
        } else if let Some(found) = positions.get(point) {
            for &index in found {
                scratch[index as usize / 64] |= 1 << (index % 64);
            }
            step(&mut row, &scratch);
            for &index in found {
                scratch[index as usize / 64] = 0;
            }
        }
    }
    let tail = n % 64;
    if tail != 0 {
        row[words - 1] |= u64::MAX << tail; // bits past the text: never zeros of the count
    }
    row.iter().map(|word| word.count_zeros() as usize).sum()
}

/// row = (row + matched) | (row - matched) with matched = row & mask, across words (one carry chain).
fn step(row: &mut [u64], mask: &[u64]) {
    let mut carry = false;
    for (word, &bits) in row.iter_mut().zip(mask) {
        let matched = *word & bits;
        let (sum, first) = word.overflowing_add(matched);
        let (sum, second) = sum.overflowing_add(carry as u64);
        *word = sum | (*word & !matched);
        carry = first || second;
    }
}

/// sum(size for the blocks of difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks()):
/// find_longest_match's dynamic programme on b's positions of each character of a, the earliest of the longest
/// matches (first in a, then in b), then the same on the parts left and right of it. With no junk the extension
/// loops of find_longest_match never move, so they are left out. Memory: linear in |a| + |b|.
pub fn matched_chars(a: &[u32], b: &[u32]) -> usize {
    let mut where_in_b: HashMap<u32, Vec<u32>> = HashMap::new();
    for (index, &point) in b.iter().enumerate() {
        where_in_b.entry(point).or_default().push(index as u32);
    }
    let none: Vec<u32> = Vec::new();
    let slots: Vec<&[u32]> = a.iter().map(|point| where_in_b.get(point).map_or(&none[..], |v| v.as_slice())).collect();
    // run[j + 1]: length of the match ending at (i, j) in the current row i; the previous row's value at j is read
    // only when a[i - 1] == b[j - 1], i.e. when that row wrote it (difflib's j2len.get(j - 1, 0)).
    let mut run = vec![0u32; b.len() + 1];
    let mut todo = vec![(0usize, a.len(), 0usize, b.len())];
    let mut total = 0usize;
    while let Some((alo, ahi, blo, bhi)) = todo.pop() {
        let (mut best, mut best_i, mut best_j) = (0usize, alo, blo);
        for i in alo..ahi {
            let found = slots[i];
            let start = found.partition_point(|&j| (j as usize) < blo);
            let end = found.partition_point(|&j| (j as usize) < bhi);
            for &j in found[start..end].iter().rev() {
                let j = j as usize;
                let length = if i > alo && j > blo && a[i - 1] == b[j - 1] { run[j] as usize + 1 } else { 1 };
                run[j + 1] = length as u32;
                // difflib keeps the first strictly longer match in (i, j) order; in this row j runs backwards, so an
                // equal match of the same row that ends earlier in b replaces it
                if length > best || (length == best && i + 1 == best_i + best && j + 1 < best_j + best) {
                    best = length;
                    best_i = i + 1 - length;
                    best_j = j + 1 - length;
                }
            }
        }
        if best > 0 {
            total += best;
            if alo < best_i && blo < best_j {
                todo.push((alo, best_i, blo, best_j));
            }
            if best_i + best < ahi && best_j + best < bhi {
                todo.push((best_i + best, ahi, best_j + best, bhi));
            }
        }
    }
    total
}
