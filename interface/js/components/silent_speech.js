/**
 * The avatar's silent speech (owner 2026-11-12): with the companion window's "silent" switch on, the answer is never read
 * aloud and the microphone never listens, but its mouth still says the words. The mouth's openness comes from the
 * text itself: each vowel group a syllable that opens and closes the mouth, at a speaking pace, with a pause at a
 * comma and a longer one at the end of a sentence. Pure functions (exported for the tests).
 */

export const RATE = 100;                 // levels a second (engine/integrations/avatar_photo.py RATE)
const SYLLABLE_S = 1 / 4.5;              // about 4.5 syllables a second: an ordinary Italian speaking pace
const COMMA_S = 0.25;
const STOP_S = 0.45;
const SPACE_S = 0.04;
const OPEN = { a: 0.9, e: 0.7, i: 0.45, o: 0.75, u: 0.5 };
const MAX_S = 60;                        // one piece is never mimed longer than this
const VOWELS = /[aeiouàèéìíòóùú]+/gi;

function plain(vowel) {
  return vowel.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase()[0] || "a";
}

/** Mouth openness 0..1, RATE a second, for `text` said at a speaking pace. */
export function textLevels(text) {
  const out = [];
  const hold = (seconds, value) => {
    for (let i = 0, n = Math.round(seconds * RATE); i < n; i++) out.push(value);
  };
  for (const piece of String(text || "").split(/(\s+|[,;:]|[.!?…]+)/)) {
    if (!piece) continue;
    if (/^[.!?…]+$/.test(piece)) { hold(STOP_S, 0); continue; }
    if (/^[,;:]$/.test(piece)) { hold(COMMA_S, 0); continue; }
    if (/^\s+$/.test(piece)) { hold(SPACE_S, 0); continue; }
    const syllables = piece.match(VOWELS) || (/[a-z0-9]/i.test(piece) ? ["e"] : []);
    for (const syllable of syllables) {
      const top = OPEN[plain(syllable)] ?? 0.6;
      const steps = Math.round(SYLLABLE_S * RATE);
      for (let i = 0; i < steps; i++) {
        const shape = Math.sin(Math.PI * (i + 0.5) / steps);          // open, then close again
        out.push(Math.round(top * shape * 100) / 100);
      }
    }
    if (out.length >= MAX_S * RATE) break;
  }
  return out.slice(0, MAX_S * RATE);
}

/** How long the silent saying of `text` lasts, in seconds. */
export function textSeconds(text) {
  return textLevels(text).length / RATE;
}
