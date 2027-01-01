// @ts-check
/**
 * The pitch of one frame of sound, for the live tuner (components/live_tuner.js): YIN (de Cheveigné and Kawahara,
 * 2002), the method music_pitch uses on a recording (engine/domains/arts/music, CarlEgid's own YIN), here in the
 * browser on the microphone's frames, so the sound never leaves the page.
 *
 *   detectPitch(samples, rate)   {hz, clarity} of the frame, or null (silence, noise, or out of minHz..maxHz)
 *   noteOf(hz, a4)               the nearest equal-tempered note: name, octave, MIDI number, cents off, its frequency
 *   steady(readings)             the median of the last readings (a steady needle, a stray octave left out)
 *   halved(samples)              the frame at half the rate (pairs averaged): a 4096-sample frame at 48 kHz reaches
 *                                the low E of a bass (41.2 Hz) at a quarter of the work
 *   tunerPitch(samples, rate)    the tuner's reading: the halved frame first, a note above 500 Hz read again at the
 *                                full rate (a short, cheap search) so high notes keep their cents
 *
 * Pure functions, no DOM: tests/interface/test_live_tuner.py runs them in node on synthetic tones.
 */

export const NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"];
export const SOLFEGE = ["Do", "Do#", "Re", "Re#", "Mi", "Fa", "Fa#", "Sol", "Sol#", "La", "La#", "Si"];
const SILENCE_RMS = 0.01;            // below this the frame is silence (no reading, the needle rests)

/**
 * @param {Float32Array | number[]} samples
 * @param {number} rate  samples per second
 * @param {{threshold?: number, minHz?: number, maxHz?: number}} [options]
 * @returns {{hz: number, clarity: number} | null}
 */
export function detectPitch(samples, rate, { threshold = 0.12, minHz = 40, maxHz = 2000 } = {}) {
  const size = samples.length;
  let energy = 0;
  for (let i = 0; i < size; i += 1) energy += samples[i] * samples[i];
  if (!size || Math.sqrt(energy / size) < SILENCE_RMS) return null;
  const minLag = Math.max(2, Math.floor(rate / maxHz));
  const maxLag = Math.min(Math.floor(rate / minHz), Math.floor(size / 2));
  if (maxLag <= minLag + 2) return null;
  const window = size - maxLag;
  const d = new Float64Array(maxLag + 2);
  for (let lag = 1; lag <= maxLag + 1; lag += 1) {          // difference function
    let sum = 0;
    for (let i = 0; i < window; i += 1) {
      const delta = samples[i] - samples[i + lag];
      sum += delta * delta;
    }
    d[lag] = sum;
  }
  const cmnd = new Float64Array(maxLag + 2);                 // cumulative mean normalised difference
  cmnd[0] = 1;
  let running = 0;
  for (let lag = 1; lag <= maxLag + 1; lag += 1) {
    running += d[lag];
    cmnd[lag] = running > 0 ? (d[lag] * lag) / running : 1;
  }
  let lag = -1;
  for (let tau = minLag; tau <= maxLag; tau += 1) {          // the first dip under the threshold, to its bottom
    if (cmnd[tau] < threshold) {
      while (tau + 1 <= maxLag && cmnd[tau + 1] < cmnd[tau]) tau += 1;
      lag = tau;
      break;
    }
  }
  if (lag < 0) return null;                                  // no clear period: noise or a chord
  const [a, b, c] = [cmnd[lag - 1], cmnd[lag], cmnd[lag + 1]];
  const bend = a + c - 2 * b;
  const exact = bend !== 0 ? lag + (a - c) / (2 * bend) : lag; // parabolic interpolation between samples
  const hz = rate / exact;
  if (!Number.isFinite(hz) || hz < minHz || hz > maxHz) return null;
  return { hz, clarity: Math.max(0, Math.min(1, 1 - b)) };
}

/**
 * @param {number} hz
 * @param {number} [a4]  the reference A4, Hz
 */
export function noteOf(hz, a4 = 440) {
  const reference = Number.isFinite(a4) && a4 >= 380 && a4 <= 500 ? a4 : 440;
  const exact = 69 + 12 * Math.log2(hz / reference);
  const midi = Math.round(exact);
  const index = ((midi % 12) + 12) % 12;
  return { name: NAMES[index], solfege: SOLFEGE[index], octave: Math.floor(midi / 12) - 1, midi,
           cents: Math.round((exact - midi) * 1000) / 10 || 0, target: reference * 2 ** ((midi - 69) / 12) };
}

/** @param {number[]} readings  the last frequencies read, Hz */
export function steady(readings) {
  const kept = readings.filter((hz) => Number.isFinite(hz) && hz > 0).sort((x, y) => x - y);
  if (!kept.length) return null;
  const middle = Math.floor(kept.length / 2);
  return kept.length % 2 ? kept[middle] : (kept[middle - 1] + kept[middle]) / 2;
}

/** @param {Float32Array | number[]} samples */
export function halved(samples) {
  const out = new Float32Array(Math.floor(samples.length / 2));
  for (let i = 0; i < out.length; i += 1) out[i] = (samples[2 * i] + samples[2 * i + 1]) / 2;
  return out;
}

/**
 * @param {Float32Array | number[]} samples
 * @param {number} rate
 */
export function tunerPitch(samples, rate) {
  if (rate < 32000) return detectPitch(samples, rate);
  const low = detectPitch(halved(samples), rate / 2);
  if (!low || low.hz < 500) return low;
  return detectPitch(samples, rate, { minHz: 400 }) || low;
}
