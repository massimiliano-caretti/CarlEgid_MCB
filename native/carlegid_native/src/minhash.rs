//! The dataset import's near-duplicate signatures (engine/domains/science/mlresearch/dataset_import/near_index.py):
//! character 5-shingles hashed with FNV-1a and murmur3's finaliser, one-permutation MinHash over 64 bins, empty bins
//! densified by rotation. One pass per row, no intermediate arrays.

const SHINGLE: usize = 5;
const BINS: usize = 64;
const FNV_OFFSET: u64 = 0xCBF2_9CE4_8422_2325;
const FNV_PRIME: u64 = 0x0000_0100_0000_01B3;
const FMIX: [u64; 2] = [0xFF51_AFD7_ED55_8CCD, 0xC4CE_B9FE_1A85_EC53];
const BIN_SHIFT: u32 = 58;
const LOW_BITS: u64 = (1 << BIN_SHIFT) - 1;
const ROTATION: u64 = 0x9E37_79B9_7F4A_7C15;

fn shingle_hash(window: &[u32]) -> u64 {
    let mut hash = FNV_OFFSET;
    for &point in window {
        hash = (hash ^ point as u64).wrapping_mul(FNV_PRIME);
    }
    for multiplier in FMIX {
        hash = (hash ^ (hash >> 33)).wrapping_mul(multiplier);
    }
    hash ^ (hash >> 33)
}

/// rows * 64 values: `codes` holds the rows one after the other, `sizes` their lengths (they add up to codes.len()).
pub fn signatures(codes: &[u32], sizes: &[usize]) -> Vec<u64> {
    let mut out = Vec::with_capacity(sizes.len() * BINS);
    let mut start = 0;
    for &size in sizes {
        let text = &codes[start..start + size];
        start += size;
        if text.is_empty() {
            out.extend([LOW_BITS; BINS]); // no shingle: every bin empty (near_index._densify)
            continue;
        }
        let mut bins = [u64::MAX; BINS]; // MAX: empty (every real value is below 2^58)
        for window in text.windows(size.min(SHINGLE)) {
            let hash = shingle_hash(window);
            let bin = &mut bins[(hash >> BIN_SHIFT) as usize];
            *bin = (*bin).min(hash & LOW_BITS);
        }
        for bin in 0..BINS {
            let mut source = bin; // the next filled bin, circularly; at least one is filled
            while bins[source % BINS] == u64::MAX {
                source += 1;
            }
            out.push(bins[source % BINS].wrapping_add(((source - bin) as u64).wrapping_mul(ROTATION)));
        }
    }
    out
}
