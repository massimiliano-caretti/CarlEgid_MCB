"""
The avatar's mouth while the voice speaks, as viseme channels (owner 2026-11-16: sync the lips better while the voice
speaks, the mouth moving as really as possible, with no regression). Until now the animated photograph's mouth
followed the loudness of the voice alone (one channel: open); with integrations.avatar_photo.visemes the avatar also
gets the lips' shapes, from the phonemes said, timed by the voice itself: Kokoro tells each
phoneme's duration (engine/sandbox/helpers/kokoro_tts.py), Piper from its patched copy
(engine/assistant/speech/piper_alignment.py). The saved voices tell nothing: their text's phonemes are aligned to the
audio only with visemes_aligned (off: measured not better than the loudness on every metric); the audio alone is
never used for the lips (measured worse), the loudness stays then, as before.

    phonemes.py   IPA symbols as mouth shapes (open, wide, round, closed, teeth) and coarticulation dominance;
                  the phonemes of a text (espeak-ng through Piper's bridge)
    features.py   what the audio tells of the mouth: energy, spectral balance, nasal murmur, formants F1 / F2 (LPC)
    align.py      the text's phonemes placed on the audio (forced alignment, Viterbi), when the voice does not tell
    track.py      the channels RATE a second: dominance coarticulation, anticipation, attack / release, lead
    store.py      the last clips spoken, by the SHA-1 of their bytes, and their tracks (built in a worker thread)

scripts/eval/lipsync_bench.py measures it against the phoneme timings Kokoro reports (docs in its header).
"""
