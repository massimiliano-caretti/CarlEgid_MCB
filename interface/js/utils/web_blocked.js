/**
 * Is the WEB button red for this user (components/web_activity.js)? Then nothing of an answer is loaded from the
 * Internet, not even on a click: a remote image or player address may carry data out.
 */

export function webBlocked() {
  return Boolean(typeof document !== "undefined" && document.getElementById?.("web-activity")?.classList.contains("blocked"));
}
