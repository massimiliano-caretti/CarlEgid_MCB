/**
 * Inline tab completion, the pure part: the text window around the cursor, when to ask at all, the snippets of
 * related open files, and the cache of the last completions (also "typed ahead": when the user types the first
 * characters of the shown completion, the rest is offered again without asking the engine).
 *
 * Only what is needed is sent: PREFIX_CHARS before the cursor, SUFFIX_CHARS after it, cut at line boundaries,
 * and at most RELATED_CHARS of other visible files of the same language.
 *
 * Pure module: no VS Code dependency (tested with `node --test`).
 */

"use strict";

const LIMITS = { prefixChars: 3000, suffixChars: 1000, relatedChars: 1200, relatedFiles: 2, cacheEntries: 64 };

/** {prefix, suffix} around a character offset, windowed at line boundaries. */
function windowAround(text, offset, limits = LIMITS) {
  const source = String(text || "");
  const at = Math.max(0, Math.min(Number(offset) || 0, source.length));
  let prefix = source.slice(Math.max(0, at - limits.prefixChars), at);
  if (at > limits.prefixChars) {
    const newline = prefix.indexOf("\n");
    if (newline >= 0 && newline < prefix.length - 1) prefix = prefix.slice(newline + 1);
  }
  let suffix = source.slice(at, at + limits.suffixChars);
  if (at + limits.suffixChars < source.length) {
    const newline = suffix.lastIndexOf("\n");
    if (newline > 0) suffix = suffix.slice(0, newline + 1);
  }
  return { prefix, suffix };
}

/**
 * Whether a completion is worth asking for: not in the middle of a word, not right after a closed statement
 * on an otherwise empty document, not when the line after the cursor already has code (except closing brackets).
 */
function shouldComplete(prefix, suffix) {
  const lineBefore = String(prefix).split("\n").pop();
  const lineAfter = String(suffix).split("\n")[0];
  if (/^[\w$]/.test(lineAfter)) return false;                              // inside a word
  if (lineAfter.trim() && !/^[\s)\]}>"'`;,:]*$/.test(lineAfter)) return false;   // code after the cursor
  if (!String(prefix).trim()) return false;                                 // empty file: nothing to go on
  if (lineBefore.length > 400) return false;                                // minified / generated line
  return true;
}

/** Snippets of related files ({path, text}) within the budget: the visible part of other editors. */
function relatedSnippets(candidates, budget = LIMITS.relatedChars, maxFiles = LIMITS.relatedFiles) {
  const result = [];
  let left = budget;
  for (const candidate of candidates || []) {
    if (result.length >= maxFiles || left < 80) break;
    const text = String((candidate && candidate.text) || "").trim();
    if (!text) continue;
    const piece = text.slice(0, left);
    result.push({ path: String(candidate.path || ""), text: piece });
    left -= piece.length;
  }
  return result;
}

/** The last completions, keyed by the text around the cursor (LRU). */
class CompletionCache {
  constructor(maxEntries = LIMITS.cacheEntries) {
    this.maxEntries = maxEntries;
    this.entries = new Map();               // key -> {prefix, suffix, completion}
  }

  static key(prefix, suffix) {
    return `${prefix.length}:${prefix.slice(-400)}\u0000${suffix.slice(0, 200)}`;
  }

  put(prefix, suffix, completion) {
    const key = CompletionCache.key(prefix, suffix);
    this.entries.delete(key);
    this.entries.set(key, { prefix, suffix, completion: String(completion || "") });
    while (this.entries.size > this.maxEntries) this.entries.delete(this.entries.keys().next().value);
  }

  /** The completion for this exact position, or the rest of an earlier one the user is typing ahead. */
  get(prefix, suffix) {
    const exact = this.entries.get(CompletionCache.key(prefix, suffix));
    if (exact && exact.prefix === prefix && exact.suffix === suffix) return exact.completion;
    for (const entry of [...this.entries.values()].reverse()) {
      if (!entry.completion || entry.suffix !== suffix || !prefix.startsWith(entry.prefix)) continue;
      const typed = prefix.slice(entry.prefix.length);
      if (typed && typed.length < entry.completion.length && entry.completion.startsWith(typed)) {
        return entry.completion.slice(typed.length);
      }
    }
    return null;
  }

  clear() {
    this.entries.clear();
  }
}

/** Text of the reasons the engine gives when it does not complete (English: translated by the caller). */
const REASON_TEXTS = {
  disabled: "Inline completion is disabled in the engine settings (editor_completion.enabled)",
  no_fim_model: "No installed model supports fill-in-the-middle: install a small one, e.g. ollama pull qwen2.5-coder:1.5b",
  model_missing: "The configured completion model is not installed",
  model_not_fim: "The configured completion model does not support fill-in-the-middle",
  would_evict: "Paused: the completion model would evict the model CarlEgid is using",
  busy: "Paused while the GPU is busy with an answer or a generation",
  error: "Inline completion failed",
  unsupported: "This CarlEgid engine does not offer inline completion: update it",
  forbidden: "Inline completion is reserved for the owner's computer",
  unreachable: "CarlEgid engine not reachable: start it with scripts/launch/start_carlegid.sh",
};

module.exports = { LIMITS, windowAround, shouldComplete, relatedSnippets, CompletionCache, REASON_TEXTS };
