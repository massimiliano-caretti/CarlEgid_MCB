/**
 * Screen reader announcements (UI audit, 27/11): the chat is drawn without a live region, so nothing told a screen
 * reader user that an answer had arrived. One visually hidden polite region of index.html (#sr-announcer) speaks
 * short notices: the end of an answer with its first sentence, an answer stopped.
 */

const CLEAR_MS = 60;            // emptied first and filled a moment later: the same text twice is announced again

/** Speaks `text` politely (after what the screen reader is saying). Nothing happens without the region. */
export function announce(text) {
  const region = typeof document !== "undefined" ? document.getElementById("sr-announcer") : null;
  if (!region || !text) return;
  region.textContent = "";
  setTimeout(() => { region.textContent = text; }, CLEAR_MS);
}

/** The first sentence of an answer as plain text (no code, no markdown marks), at most `max` characters. */
export function firstSentence(markdown, max = 160) {
  const plain = String(markdown || "")
    .replace(/```[\s\S]*?(```|$)/g, " ")               // code blocks are not read out
    .replace(/!\[[^\]]*\]\([^)]*\)/g, " ")              // images
    .replace(/\[([^\]]*)\]\([^)]*\)/g, "$1")            // links: their text
    .replace(/^\s{0,3}(#{1,6}|>|[-*+]|\d+[.)])\s+/gm, "") // headings, quotes, list marks
    .replace(/[*_`~|]+/g, "")
    .replace(/\s+/g, " ")
    .trim();
  const end = plain.search(/[.!?…](\s|$)/);
  const sentence = end >= 0 ? plain.slice(0, end + 1) : plain;
  return sentence.length > max ? `${sentence.slice(0, max - 1).trimEnd()}…` : sentence;
}
