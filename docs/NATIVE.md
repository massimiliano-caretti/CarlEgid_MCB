# carlegid_native: the optional native ports

`carlegid_native` is a small Rust library with a Python binding (PyO3, `native/carlegid_native/`). It holds faster
versions of a few pure functions that the engine measured as hot. Each one is a candidate of a port in
`engine/core/ports.py`, and the Python reference of that port stays the definition of the result. The library
returns exactly what the reference returns: the same integers, the same signatures and the same floats, bit for bit.
It is optional. Without it nothing changes and the references run, as before.

## Building it

```bash
python scripts/install/build_native.py          # cargo build --release --locked, into ~/.local/share/carlegid/native/
python scripts/install/build_native.py --check  # built? loadable? from today's source?
```

- It needs Rust's `cargo` and Python 3.12 or later. One stable-ABI library (`carlegid_native.abi3.so`) serves every
  Python from 3.12 on. It is built and tested on Linux only for now.
- Cargo builds in `~/.cache/carlegid/native-target`. Nothing is written into the repository or into a Python
  environment: the shared conda environments stay read-only. `XDG_DATA_HOME` and `XDG_CACHE_HOME` are honoured,
  and `CARLEGID_NATIVE_LIB` points the engine at another copy.
- The engine loads it lazily, at the first use of a port, so the start-up module set does not change. A running
  engine picks a new build up at its next start.
- The library carries an API number. The engine refuses a library built for another API, and the ports then keep
  their references. `--check` also reports whether the library was built from the source now in `native/`.

## What it holds

| Port | Reference | Measured on the same machine, median, reference → native |
|---|---|---|
| `matched_chars` | `echo_guard.matched_chars_reference` (difflib's matching blocks) | echo guard, two near-identical answers: 1,500 chars 26.5 → 1.3 ms; 6,000 chars 396 → 13.6 ms |
| `lcs_length` | `echo_guard.lcs_length` (bit-parallel LCS bound) | two different 6,000-char answers: 6.9 → 2.4 ms |
| `minhash_signatures` | `near_index.signatures_reference` (NumPy) | 1,000 rows × 700 chars 16.1 → 3.5 ms; 10,000-row import 367 → 320 ms |
| `cosine_rows` | `similarity.cosine_rows_reference` (`cosine` per row) | agent offers, 100 vectors × 1,024: `similarity_scores` 2.2 → 0.6 ms |
| `tokenize` | `virtual_context.index.tokenize_reference` (the chat archive's search tokens); the Python default is `tokenize_fast` | 1,000 code chunks (1.46 MB): tokenize 114 → 31 ms, a long chat's first archive search 138 → 55 ms; 1,000 chunks of Italian and English chat text 93 → 35 ms and 113 → 57 ms |

The figures come from 2026-12-21, the tokenizer's from 2026-12-22 (`bench/latency/archive_index.py`, `tokenize_fast`
→ native). Every comparison alternated the Python and the native port.

- **Echo guard.** `similarity()` counts the comparisons that reach the quick ratios (`echo_guard.compare`) and the
  ones that reach the exact matcher (`echo_guard.exact`). Both appear in the phase timings of
  `GET /api/system/performance`. The threshold (0.9), the repeat and rewrite exemptions and the hand-off to a worker
  thread above 2,000 characters are unchanged. The ratio is `2.0 * matched / (|a| + |b|)`, the expression difflib
  uses. The LCS keeps a bit mask only for the code points that occur at least once every four words of the longer
  text. The masks therefore stay within 32 bytes per character, however many distinct code points there are.
- **Dataset import.** The NumPy reference itself became faster first: the empty bins of a whole batch are now filled
  at once, and the hashes are computed in place. A 10,000-row import went from 432 to 344 ms without the library.
  The library hashes each row in one pass. The tests check the signatures, the duplicate pairs, the kept rows, the
  order and the exported splits on duplicate-heavy, multilingual and short-row sets. The peak RSS of a 100,000-row
  import is the same, about 98-100 MB.
- **Agent offers.** `similarity.text_cosines` keeps the rows of the cached embeddings while they are the very same
  vector objects. The library packs them once, never once per request. CPython 3.12's `sum()` of floats is
  compensated (Neumaier). The native sum follows the same steps: it starts from the integer 0, and it adds the
  compensation only when it is non-zero and finite. NumPy's matrix product differed in the last bits and is not
  used. Rows that are not one width of plain floats, such as integers or mismatched lengths, take the reference.

- **Archive tokenizer.** Its adapter is `engine/agents/virtual_context/native_tokens.py` (it needs the tokenizer's
  stopwords, and `engine.core` imports no other engine package). It takes a text whose letters and digits are all
  Latin-1 characters (code, English, Italian and the other Western European languages), one byte per character.
  Python's own rules come with it as tables that the adapter computes once from Python itself: which of the 256
  characters `re`'s `\w` and `\d` match, and `str.lower()` of each. The library decides no Unicode property.
  Characters beyond Latin-1 that are not letters or digits (curly quotes, dashes, the euro sign, emoji, lone
  surrogates) only separate words and paths, so they pass as `?`, which does the same. A text with a letter or digit
  beyond Latin-1 (CJK, Greek, Cyrillic) keeps the Python tokenizer. The order is the reference's: the paths first,
  then each word and its parts. A library built before this function existed still loads (the API stays 1) and the
  Python tokenizer runs.

## Rolling back

- `CARLEGID_REFERENCE_PORTS=1` forces every reference, also with the library built.
- Deleting `~/.local/share/carlegid/native/` removes the library. Nothing else depends on it.

## Tests

- `tests/unit/core/test_ports_contract.py` runs every port's golden and property cases against every
  implementation that imports.
- `tests/unit/core/test_native_ports.py` compares the library with the references on thousands of random inputs:
  multilingual and adversarial texts, lone surrogates, zero vectors, ties and sums that overflow. It also checks the
  loader's refusals. Its comparisons are skipped cleanly when the library is not built.

The Rust crates and their licences are listed in `docs/THIRD_PARTY_NOTICES.md`.
