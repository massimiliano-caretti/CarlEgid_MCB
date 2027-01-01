/**
 * Work on the older turns of a long chat that only matters once the person scrolls near them (PERF-7): the buttons
 * under a turn (copy, rate, delete...: about a third of a long chat's DOM nodes, shown only on hover) and the colours
 * of its code blocks. Their text is already in the page, so the browser's find (Ctrl+F), selection, copy, the chat
 * search and screen readers reach every turn as before; only what has no text of its own waits.
 *
 *   whenNear(element, work)   runs `work` once, when `element` comes within NEAR_MARGIN_PX of the chat's view (or
 *                             is hovered or focused first); at once where IntersectionObserver is missing
 *   nearScheduler()           the same as a function for the turn views (null: no observer, everything now)
 *   runNow(element)           what waits for `element`, now (the chat search marks code: its colours first)
 *   forgetPending()           the chat is drawn again: what waited for its old turns is dropped
 */

// Far enough that a person scrolling (or tabbing from turn to turn) never reaches a turn before its buttons exist
const NEAR_MARGIN_PX = 1500;

const waiting = new Map();          // element -> [work...]
let observer = null;

/** Runs what waits for `element` now (nothing if it already ran). */
export function runNow(element) {
  const works = waiting.get(element);
  if (!works) return;
  waiting.delete(element);
  observer?.unobserve(element);
  for (const work of works) {
    try { work(); } catch (error) { console.error(error); }
  }
}

function watcher() {
  if (observer || typeof IntersectionObserver !== "function") return observer;
  const root = document.getElementById("chat-scroll");
  observer = new IntersectionObserver((entries) => {
    for (const entry of entries) if (entry.isIntersecting) runNow(entry.target);
  }, { root: root && root.contains(document.getElementById("chat-column")) ? root : null,
    rootMargin: `${NEAR_MARGIN_PX}px 0px` });
  return observer;
}

/** Runs `work` once `element` nears the chat's view; at once without IntersectionObserver. */
export function whenNear(element, work) {
  if (!watcher()) {
    work();
    return;
  }
  const works = waiting.get(element);
  if (works) {
    works.push(work);
    return;
  }
  waiting.set(element, [work]);
  observer.observe(element);
  // A pointer or the keyboard got there first (a jump, a fast drag of the scrollbar): the work is done at once
  const now = () => {
    element.removeEventListener("pointerenter", now);
    element.removeEventListener("focusin", now);
    runNow(element);
  };
  element.addEventListener("pointerenter", now);
  element.addEventListener("focusin", now);
}

/** A scheduler for the turn views: `(element, work) => ...`, or null when everything is drawn at once anyway. */
export function nearScheduler() {
  return watcher() ? whenNear : null;
}

/** Drops the work still waiting (its turns left the page). */
export function forgetPending() {
  for (const element of waiting.keys()) observer?.unobserve(element);
  waiting.clear();
}
