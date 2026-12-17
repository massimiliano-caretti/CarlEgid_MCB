// @ts-check
/**
 * The local session of this computer's browser (SEC-16b, engine/security/auth/local_proof.py).
 *
 * With server.local_owner_proof on, a request from this computer is the owner only with a proof. A page cannot read
 * the key file, so the launcher (start_carlegid.sh, open_carlegid.sh, `carlegid open`) opens the interface at
 * #local_code=<one-time code>: claimLocalSession() removes it from the address and the history at once, trades it for
 * a local session (POST /api/auth/local/session) and keeps the session in this browser, beside the account's token.
 * The session then goes with every request as the X-CarlEgid-Local-Proof header, and as ?local_proof= on the links and
 * WebSockets the browser opens itself (engine_client.js authHeaders / withToken). Signing out of an account keeps it.
 * A program that opens one page of the interface (the VS Code extension: a chat, the board, a "/" command) adds it as
 * #local_code=<code>&next=<route>: the address becomes #<route> (a hash route such as /c/<id>; letters, digits and
 * / - _ . only, never "//": nothing that could name another site). A malformed route is ignored: the page opens at home.
 */

const STORAGE_KEY = "carlegid.localProof";
const CODE_PATTERN = /^#local_code=([A-Za-z0-9_-]{16,128})(?:&next=(.*))?$/;
const ROUTE_PATTERN = /^\/[A-Za-z0-9\/_.-]{0,256}$/;
export const LOCAL_PROOF_HEADER = "X-CarlEgid-Local-Proof";

/** The local session kept in this browser, or null. */
export function localSession() {
  try { return localStorage.getItem(STORAGE_KEY); } catch (_) { return null; }
}

function keep(token) {
  try {
    if (token) localStorage.setItem(STORAGE_KEY, token);
    else localStorage.removeItem(STORAGE_KEY);
  } catch (_) { /* storage not available */ }
}

/** The header of the local session ({} without one). */
export function localProofHeaders() {
  const token = localSession();
  return token ? { [LOCAL_PROOF_HEADER]: token } : {};
}

/** The address with the local session as a parameter (links and WebSockets: GET only, never the key itself). */
export function withLocalProof(url) {
  const token = localSession();
  return token ? `${url}${url.includes("?") ? "&" : "?"}local_proof=${encodeURIComponent(token)}` : url;
}

/**
 * The page to show after the code: a hash route of the interface ("/c/<id>", "/board"), or "" (home, also when malformed).
 * @param {string|null|undefined} route
 * @returns {string}
 */
export function safeRoute(route) {
  const text = String(route || "");
  return ROUTE_PATTERN.test(text) && !text.includes("//") ? text : "";
}

/**
 * The one-time code of the launcher, if the page was opened with one: out of the address first (it never stays in
 * the history; a valid &next= route takes its place, read by the router of main.js after this resolves), then traded
 * for the local session. Resolves to the client, whatever happens (no code: nothing done).
 * @template {{baseUrl: string}} T
 * @param {T} client
 * @returns {Promise<T>}
 */
export async function claimLocalSession(client) {
  const found = location.hash.match(CODE_PATTERN);
  if (!found) return client;
  const route = safeRoute(found[2]);
  history.replaceState(null, "", location.pathname + location.search + (route ? `#${route}` : ""));
  try {
    const response = await fetch(`${client.baseUrl}/api/auth/local/session`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ code: found[1] }),
    });
    if (response.ok) keep((await response.json()).token);
    else console.warn("CarlEgid: the launcher's sign-in code was refused", response.status);
  } catch (error) {
    console.warn("CarlEgid: the launcher's sign-in code could not be used", error);
  }
  return client;
}
