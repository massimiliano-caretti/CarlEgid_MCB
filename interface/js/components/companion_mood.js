/**
 * Expression of a companion chosen from the text it is saying (cheap heuristic, no model call):
 * emoji, a few multilingual keywords (English and Italian first) and punctuation.
 * Returns one of: "happy", "sad", "surprised", "thoughtful", "neutral".
 */

const CUES = {
  happy: {
    emoji: /😀|😃|😄|😁|😊|🙂|😉|🥳|🎉|👍|❤|💪|✨|🌟/u,
    words: /\b(great|glad|happy|awesome|wonderful|fantastic|congratulations|congrats|well done|excellent|perfect|love|enjoy|fun|yay|hooray|bravo|ottimo|felice|contento|contenta|fantastico|perfetto|complimenti|benissimo|evviva|che bello|splendido|genial|génial|super|toll|wunderbar|parfait|excelente|feliz)\b/i,
  },
  sad: {
    emoji: /😢|😞|😔|😟|☹|🙁|💔|😭/u,
    words: /\b(sorry|unfortunately|sad|sadly|regret|apologi[sz]e|condolences|loss|difficult time|mi dispiace|purtroppo|triste|peccato|condoglianze|scusa|scusami|désolé|malheureusement|lo siento|leider|traurig)\b/i,
  },
  surprised: {
    emoji: /😮|😲|😯|🤯|😳|❗|‼/u,
    words: /\b(wow|whoa|amazing|incredible|unbelievable|no way|surprising|astonishing|incredibile|caspita|accidenti|pazzesco|sorprendente|increíble|incroyable|unglaublich)\b/i,
  },
  thoughtful: {
    emoji: /🤔|💭|🧐/u,
    words: /\b(hmm+|let me think|i think|perhaps|maybe|it depends|on the other hand|consider|interesting question|vediamo|forse|dipende|d'altra parte|penso che|credo che|riflettiamo|considera|peut-être|quizás|vielleicht)\b/i,
  },
};

/** Expression for a sentence or an answer. */
export function detectExpression(text) {
  const sample = String(text || "").slice(0, 600);
  if (!sample.trim()) return "neutral";
  const scores = { happy: 0, sad: 0, surprised: 0, thoughtful: 0 };
  for (const [name, cue] of Object.entries(CUES)) {
    if (cue.emoji.test(sample)) scores[name] += 2;
    const matches = sample.match(new RegExp(cue.words.source, "gi"));
    if (matches) scores[name] += matches.length;
  }
  const exclamations = (sample.match(/!/g) || []).length;
  const questions = (sample.match(/\?/g) || []).length;
  if (exclamations >= 2 && scores.sad === 0) scores.happy += 1;
  if (/[?!]{2,}|!\?|\?!/.test(sample)) scores.surprised += 1;
  if (questions >= 1 && scores.happy + scores.sad + scores.surprised === 0) scores.thoughtful += 0.5;
  const [best, value] = Object.entries(scores).sort((a, b) => b[1] - a[1])[0];
  return value >= 1 ? best : "neutral";
}
