"""
The phonemes of a text placed on its audio (forced alignment), for the voices that do not tell when they say each
one (Piper, the saved voices): a left-to-right hidden Markov model with one chain of states per phoneme (the
standard forced aligner of speech recognition: Young et al., the HTK book; Viterbi 1967), its emissions not
learned but scored from the acoustic classes the features of features.py separate (silence, vowel with its expected
formants, nasal murmur, stop closure and burst, sibilant and weak fricatives, approximants; Ladefoged & Johnson,
"A Course in Phonetics"), each phoneme lasting at least MIN_FRAMES. Pauses (spaces, punctuation) are optional. Pure
numpy: frames x states, a few ms for a sentence.

  align(symbols, features, frame_rate) -> [(start_s, end_s, symbol)] or None (nothing to align)
"""

from __future__ import annotations

import numpy as np

from engine.integrations.lipsync.phonemes import SHAPES

NASALS, STOPS = set("mnɲŋɱ"), set("pbtdkgɡʔ")
SIBILANTS, WEAK = set("szSʃʒʦʣʧʤç"), set("fvθðhxɣ")
APPROXIMANTS = set("lrɾjwʎɹɫʍʁʝ")
MIN_FRAMES = {"vowel": 3, "pause": 1}         # frames (10 ms each at 100 a second); the other classes 2
MEAN_FRAMES = {"vowel": 8.0, "pause": 12.0}   # expected length, for the stay / move-on probabilities; others 6
NEG = -1e9
SNAP_FRAMES = 4                               # a bilabial may move this much to its closure (40 ms)


def kind(symbol: str) -> str:
    if symbol == " ":
        return "pause"
    if symbol in NASALS:
        return "nasal"
    if symbol in STOPS:
        return "stop"
    if symbol in SIBILANTS:
        return "sibilant"
    if symbol in WEAK:
        return "weak"
    if symbol in APPROXIMANTS:
        return "approximant"
    return "vowel"


def _gauss(value: np.ndarray, mean: float, spread: float) -> np.ndarray:
    return -0.5 * ((value - mean) / spread) ** 2


def _emissions(f: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    """Log-scores of each class, one a frame (vowels separately, by their formants)."""
    e, v, h, n, z = f["energy"], f["voiced"], f["high"], f["nasal"], np.clip(f["zcr"] * 4, 0, 1)
    silence = _gauss(e, 0.0, 0.12)
    return {
        "pause": silence,
        "voice": _gauss(e, 0.85, 0.22) + _gauss(v, 0.85, 0.25) + _gauss(h, 0.05, 0.2),
        "nasal": _gauss(e, 0.62, 0.18) + _gauss(n, 0.75, 0.2) + _gauss(h, 0.03, 0.15),
        "stop": np.maximum(_gauss(e, 0.12, 0.18), _gauss(h, 0.55, 0.3) + _gauss(e, 0.45, 0.25)) - 0.3,
        "sibilant": _gauss(h, 0.8, 0.22) + _gauss(z, 0.8, 0.35) + _gauss(e, 0.6, 0.3),
        "weak": _gauss(e, 0.4, 0.22) + _gauss(h, 0.45, 0.3) + _gauss(v, 0.4, 0.4),
        "approximant": _gauss(e, 0.72, 0.2) + _gauss(v, 0.9, 0.2) + _gauss(f["f1"], 380.0, 150.0),
    }


def _vowel_score(f: dict[str, np.ndarray], voice: np.ndarray, symbol: str) -> np.ndarray:
    shape = SHAPES.get(symbol, ((0.4, 0.2, 0.2, 0, 0), None))[0]
    f1 = 270.0 + 560.0 * shape[0]                       # the jaw's opening raises F1
    f2 = 1450.0 + 850.0 * shape[1] - 750.0 * shape[2]   # spread lips raise F2, rounded ones lower it
    weight = np.clip(f["voiced"] * 1.2, 0, 1)           # formants of a voiceless frame mean nothing
    return voice + weight * (_gauss(f["f1"], f1, 200.0) + _gauss(f["f2"], f2, 450.0))


def align(symbols: list[tuple[str, float]], f: dict[str, np.ndarray], frame_rate: int) -> list[tuple[float, float, str]] | None:
    """`symbols`: (symbol, share) as phonemes.expand returns them; pauses around the whole are optional too."""
    sequence = [(" ", 1.0)] + [s for s in symbols] + [(" ", 1.0)]
    count = len(f["energy"])
    if count < 2 or len(sequence) <= 2:
        return None
    scores = _emissions(f)
    states, owner, optional, first = [], [], [], []
    for index, (symbol, share) in enumerate(sequence):
        group = kind(symbol)
        emission = _vowel_score(f, scores["voice"], symbol) if group == "vowel" else scores[group]
        length = MIN_FRAMES.get(group, 2) if share >= 1 or group == "pause" else max(1, MIN_FRAMES.get(group, 2) - 1)
        first.append(len(states))
        for _ in range(length):
            states.append(emission)
            owner.append(index)
        optional.append(group == "pause")
    emissions = np.vstack(states)                                      # (S, T)
    owner_arr = np.array(owner)
    s_count = len(states)
    mean = np.array([MEAN_FRAMES.get(kind(sequence[i][0]), 6.0) * sequence[i][1] for i in owner])
    stay = np.log(1 - 1 / np.maximum(mean, 1.5))
    move = np.log(1 / np.maximum(mean, 1.5))
    last_of = np.array([i == s_count - 1 or owner[i + 1] != owner[i] for i in range(s_count)])
    loops = np.where(last_of, stay, NEG)                               # only a phoneme's last state repeats
    advance = np.where(last_of, move, 0.0)                             # inside its minimum length: always on
    # skipping an optional pause: from the last state of the phoneme before it to the first of the one after it
    skip_from = np.full(s_count, -1)
    for index in range(1, len(sequence) - 1):
        if optional[index]:
            skip_from[first[index + 1]] = first[index] - 1
    score = np.full(s_count, NEG)
    score[0] = emissions[0, 0]
    if optional[0]:
        score[first[1]] = emissions[first[1], 0]
    back = np.zeros((count, s_count), np.int32)
    idx = np.arange(s_count)
    has_skip = skip_from >= 0
    for t in range(1, count):
        from_self = score + loops
        from_prev = np.concatenate([[NEG], score[:-1] + advance[:-1]])
        best, origin = from_self, idx.copy()
        better = from_prev > best
        best, origin = np.where(better, from_prev, best), np.where(better, idx - 1, origin)
        if has_skip.any():
            skipped = np.where(has_skip, score[np.maximum(skip_from, 0)] + advance[np.maximum(skip_from, 0)], NEG)
            better = skipped > best
            best, origin = np.where(better, skipped, best), np.where(better, skip_from, origin)
        score = best + emissions[:, t]
        back[t] = origin
    end = s_count - 1 if score[s_count - 1] >= score[first[-1] - 1] else first[-1] - 1   # the last pause optional
    path = np.empty(count, np.int32)
    path[-1] = end
    for t in range(count - 1, 0, -1):
        path[t - 1] = back[t, path[t]]
    labels = owner_arr[path]
    runs: list[list] = []
    start = 0
    for t in range(1, count + 1):
        if t == count or labels[t] != labels[start]:
            runs.append([start, t, sequence[labels[start]][0]])
            start = t
    _snap_labials(runs, f)
    return [(a / frame_rate, b / frame_rate, symbol) for a, b, symbol in runs if b > a]


def _snap_labials(runs: list[list], f: dict[str, np.ndarray]) -> None:
    """Each bilabial moved (by up to SNAP_FRAMES, within its neighbours) to where the lips are most surely shut:
    the quietest stretch for p and b (the closure's silence or voice bar), the strongest murmur for m."""
    e = f["energy"]
    murmur = f["nasal"] * f["voiced"] * (1 - f["high"])
    for i in range(1, len(runs) - 1):
        a, b, symbol = runs[i]
        if symbol not in "mbp" or b - a < 1:
            continue
        evidence = murmur - 0.3 * e if symbol == "m" else -e
        length = b - a
        lo = max(runs[i - 1][0] + 1, a - SNAP_FRAMES)
        hi = min(runs[i + 1][1] - 1 - length, a + SNAP_FRAMES)
        if hi <= lo:
            continue
        sums = [evidence[x:x + length].sum() for x in range(lo, hi + 1)]
        moved = lo + int(np.argmax(sums))
        runs[i - 1][1], runs[i][0], runs[i][1], runs[i + 1][0] = moved, moved, moved + length, moved + length


__all__ = ["align", "kind"]
