/**
 * Incremental rendering of an answer while it streams.
 *
 * The text of an answer only grows. Everything before the last "safe" block boundary is
 * already final: it is rendered ONCE and kept, and at every update only the open tail
 * (the last paragraph, list, table or code block still being written) is parsed again.
 * When the answer ends the whole text is rendered again from scratch as before, so the
 * final result is identical to a full render.
 *
 * A boundary is safe at the start of a complete line that follows a blank line, is not
 * indented (no indented code or list continuation), is not a list item (a list split in
 * two would render as two lists) and lies outside code fences and display formulas.
 */

const FENCE = /^ {0,3}(`{3,}|~{3,})/;
const LIST_ITEM = /^([*+-]|\d{1,9}[.)])(\s|$)/;

/**
 * Index (>= from) where the stable part of `text` ends; `from` must itself be a boundary
 * returned before (or 0). Returns `from` when no new boundary is available.
 */
export function stableBoundary(text, from = 0) {
  let boundary = from;
  let fence = null;                // marker of the open code fence ("```", "~~~~", ...)
  let displayDollars = 0;          // "$$" seen outside code (odd = a display formula is open)
  let openBrackets = 0;            // \[ ... \] display formulas still open
  let previousBlank = false;
  let position = from;
  while (position < text.length) {
    const end = text.indexOf("\n", position);
    if (end === -1) break;         // the last line is still being written
    const line = text.slice(position, end);
    const blank = line.trim() === "";
    if (fence) {
      const match = line.match(FENCE);
      if (match && match[1][0] === fence[0] && match[1].length >= fence.length && line.trim() === match[1]) fence = null;
    } else {
      const match = line.match(FENCE);
      const balanced = displayDollars % 2 === 0 && openBrackets === 0;
      if (previousBlank && !blank && balanced && !/^\s/.test(line) && !LIST_ITEM.test(line)) boundary = position;
      if (match) {
        fence = match[1];
      } else {
        displayDollars += (line.match(/\$\$/g) || []).length;
        openBrackets += (line.match(/\\\[/g) || []).length - (line.match(/\\\]/g) || []).length;
        if (openBrackets < 0) openBrackets = 0;
      }
    }
    previousBlank = blank;
    position = end + 1;
  }
  return boundary;
}

/**
 * {node, end} when the tail is one open, uncoloured fenced code block whose text node holds its code: `end` is the
 * offset of the text up to which the node holds it (a final newline the renderer left out is appended later).
 */
export function openCodeOf(tail, tailText, offset) {
  const fence = /^(?:```|~~~)[^\n`~]*\n/.exec(tailText);
  const blocks = tail.filter((node) => node.nodeType !== 3 || node.data.trim());
  if (!fence || blocks.length !== 1 || blocks[0].nodeType !== 1) return null;
  const code = blocks[0].querySelector("pre > code");
  const node = code && code.childNodes.length === 1 ? code.firstChild : null;
  const body = tailText.slice(fence[0].length);
  if (!node || node.nodeType !== 3 || !body.startsWith(node.data) || body.slice(node.data.length).trim()) return null;
  return { node, end: offset + fence[0].length + node.data.length };
}

/**
 * P2-1: an uncoloured code block still open (colour off on this machine, a language or a size the highlighter leaves
 * plain) grows by appending the new text to its text node; any fence character in the new text (it may close the
 * block) takes the full path. Exact: state.openCode is set only when the node held the tail's code. True = done.
 */
export function appendToOpenCode(state, text) {
  const code = state.openCode;
  state.openCode = null;
  if (!code || text.length < state.length || /[`~]/.test(text.slice(state.length - 2))) return false;
  code.node.appendData(text.slice(code.end));
  state.length = code.end = text.length;
  state.openCode = code;
  return true;
}
