// @ts-check
/**
 * The fuzzy finder of the command palette (UNS-19): pure functions, no DOM, tested in node.
 *
 *   fold(text)                  lower case without accents ("É" -> "e"), so "perche" finds "Perché"
 *   matchText(query, text)      {score, positions} when every character of the query appears in order, else null;
 *                               a word start, a run of characters and the start of the text score more, gaps less
 *   rankEntries(entries, query) the entries whose label (or keywords) match every word of the query, best first;
 *                               ties keep the order of the sources (recent chats before older ones)
 *   defaultView(entries)        what an empty box lists: the recent choices, a few chats, every page, the actions
 *   prefixFilter(query)         "/" at the start keeps only the commands ({kinds, query} without it)
 *
 * An entry is { key, kind, label, detail?, keywords?, boost? }: boost (0..1) lifts the entries chosen lately.
 */

const WORD_BREAK = /[\s\-_/:.,;()[\]'"·›]/;
const START_BONUS = 12;
const WORD_BONUS = 8;
const RUN_BONUS = 5;
const CHAR_SCORE = 2;
const GAP_COST = 1;
const MAX_GAP_COST = 6;
const SUBSTRING_BONUS = 20;
const BOOST_SCORE = 15;
const KEYWORD_FACTOR = 0.6;          // a match in the keywords only counts a little less than one in the label

/** @param {string} text */
export function fold(text) {
  return String(text || "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
}

/**
 * @param {string} query  already folded, one word
 * @param {string} text
 * @returns {{score: number, positions: number[]} | null}
 */
export function matchText(query, text) {
  if (!query) return { score: 0, positions: [] };
  const folded = fold(text);
  if (folded.length !== String(text || "").length) return matchFolded(query, folded, false);   // a ligature changed the length
  return matchFolded(query, folded, true);
}

function matchFolded(query, folded, keepPositions) {
  const positions = [];
  let score = 0;
  let from = 0;
  let previous = -2;
  for (const char of query) {
    const at = bestIndex(folded, char, from, previous);
    if (at < 0) return null;
    const wordStart = at === 0 || WORD_BREAK.test(folded[at - 1]);
    score += CHAR_SCORE + (at === 0 ? START_BONUS : 0) + (wordStart ? WORD_BONUS : 0) + (at === previous + 1 ? RUN_BONUS : 0);
    if (previous >= 0 && at > previous + 1) score -= Math.min(MAX_GAP_COST, (at - previous - 1) * GAP_COST);
    positions.push(at);
    previous = at;
    from = at + 1;
  }
  const contiguous = folded.indexOf(query);
  if (contiguous >= 0) score += SUBSTRING_BONUS + (contiguous === 0 ? SUBSTRING_BONUS : 0);
  return { score, positions: keepPositions ? positions : [] };
}

/** The next index of `char`: right after the previous match when it is there, else a word start, else the first. */
function bestIndex(folded, char, from, previous) {
  const first = folded.indexOf(char, from);
  if (first < 0 || first === previous + 1) return first;
  for (let at = first; at >= 0; at = folded.indexOf(char, at + 1)) {
    if (at === 0 || WORD_BREAK.test(folded[at - 1])) return at;
  }
  return first;
}

/** "/mo" -> { kinds: ["command", "model", "option"], query: "mo" }; anything else: every kind. */
export function prefixFilter(query) {
  const text = String(query || "");
  if (text.startsWith("/")) return { kinds: ["command", "model", "option"], query: text.slice(1) };
  return { kinds: null, query: text };
}

/**
 * @template {{key: string, kind: string, label: string, keywords?: string, boost?: number}} E
 * @param {E[]} entries @param {string} query @param {number} [limit]
 * @returns {{entry: E, score: number, positions: number[]}[]}
 */
export function rankEntries(entries, query, limit = 60) {
  const { kinds, query: text } = prefixFilter(query);
  const words = fold(text).split(/\s+/).filter(Boolean);
  if (!words.length && !kinds) return defaultView(entries).slice(0, limit).map((entry) => ({ entry, score: 0, positions: [] }));
  const found = [];
  entries.forEach((entry, index) => {
    if (kinds && !kinds.includes(entry.kind)) return;
    let score = (entry.boost || 0) * BOOST_SCORE;
    const positions = new Set();
    for (const word of words) {
      const inLabel = matchText(word, entry.label);
      const inKeywords = entry.keywords ? matchText(word, entry.keywords) : null;
      if (!inLabel && !inKeywords) return;
      if (inLabel && (!inKeywords || inLabel.score >= inKeywords.score * KEYWORD_FACTOR)) {
        score += inLabel.score;
        inLabel.positions.forEach((at) => positions.add(at));
      } else if (inKeywords) {
        score += inKeywords.score * KEYWORD_FACTOR;
      }
    }
    found.push({ entry, score, positions: [...positions].sort((a, b) => a - b), index });
  });
  if (words.length) found.sort((a, b) => b.score - a.score || a.index - b.index);
  return found.slice(0, limit).map(({ entry, score, positions }) => ({ entry, score, positions }));
}

// What an empty box shows of each kind (undefined = all): a few recent chats and every page; the rest is a few letters away
const DEFAULT_QUOTAS = { chat: 8, setting: 0, command: 0, model: 0, option: 0 };

/**
 * The list of an empty box: the entries chosen lately first (the latest on top), then each kind within its quota.
 * @template {{kind: string, boost?: number}} E @param {E[]} entries @returns {E[]}
 */
export function defaultView(entries, quotas = DEFAULT_QUOTAS) {
  const lifted = entries.filter((entry) => entry.boost).sort((a, b) => (b.boost || 0) - (a.boost || 0));
  const used = {};
  const rest = entries.filter((entry) => {
    if (entry.boost) return false;
    used[entry.kind] = (used[entry.kind] || 0) + 1;
    return quotas[entry.kind] === undefined || used[entry.kind] <= quotas[entry.kind];
  });
  return [...lifted, ...rest];
}

/**
 * The label cut into [text, matched] pieces for the highlight (no HTML: the caller makes the nodes).
 * @param {string} label @param {number[]} positions
 * @returns {[string, boolean][]}
 */
export function highlightPieces(label, positions) {
  const marks = new Set(positions);
  const pieces = [];
  for (let at = 0; at < label.length; at += 1) {
    const on = marks.has(at);
    const last = pieces[pieces.length - 1];
    if (last && last[1] === on) last[0] += label[at];
    else pieces.push([label[at], on]);
  }
  return /** @type {[string, boolean][]} */ (pieces);
}
