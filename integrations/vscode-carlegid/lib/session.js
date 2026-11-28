/**
 * The user's sign-in from the editor (accounts are mandatory: every chat belongs to its user).
 *
 * POST /api/auth/login {username, password[, code]} answers {user, token} or {totp_required: true} (then the same
 * call with the authenticator code). The token lives only in VS Code's SecretStorage (never in settings, logs or
 * messages) and goes with every request as "Authorization: Bearer <token>"; media links opened outside the editor
 * carry it as ?token=. A 401 clears it: the next request asks to sign in again.
 *
 * Pure module: the secret store and the questions are injected (tested with `node --test`).
 */

"use strict";

const TOKEN_KEY = "carlegid.sessionToken";
const USER_KEY = "carlegid.signedInUser";

class Session {
  /**
   * @param {{ secrets: {get, store, delete}, state: {get, update} }} stores  SecretStorage and globalState
   */
  constructor({ secrets, state }) {
    this.secrets = secrets;
    this.state = state;
    this.token = null;
    this.loaded = false;
  }

  async load() {
    if (!this.loaded) {
      this.token = (await this.secrets.get(TOKEN_KEY)) || null;
      this.loaded = true;
    }
    return this.token;
  }

  current() {
    return this.token;
  }

  user() {
    return this.state.get(USER_KEY) || null;
  }

  /** The display name for the status bar ("" when signed out). */
  label() {
    const user = this.user();
    return this.token && user ? String(user.display_name || user.username || "") : "";
  }

  async save(token, user) {
    this.token = token;
    this.loaded = true;
    await this.secrets.store(TOKEN_KEY, token);
    await this.state.update(USER_KEY, user ? { id: user.id, username: user.username, display_name: user.display_name } : undefined);
  }

  async clear() {
    this.token = null;
    this.loaded = true;
    await this.secrets.delete(TOKEN_KEY);
    await this.state.update(USER_KEY, undefined);
  }

  /**
   * Signs in: `ask` gives {username, password} (null = cancelled) and the code when the account wants one.
   * Returns the user, or null when cancelled. Errors of the engine (wrong password, too many attempts) are thrown.
   * @param {{ request: Function }} client  EngineClient
   * @param {{ credentials: () => Promise<{username, password}|null>, code: () => Promise<string|null> }} ask
   */
  async signIn(client, ask) {
    const given = await ask.credentials();
    if (!given) return null;
    let answer = await client.request("/api/auth/login", { method: "POST", body: given, anonymous: true });
    if (answer && answer.totp_required) {
      const code = await ask.code();
      if (!code) return null;
      answer = await client.request("/api/auth/login", { method: "POST", body: { ...given, code }, anonymous: true });
    }
    if (!answer || !answer.token) throw new Error("the engine gave no session");
    await this.save(answer.token, answer.user);
    return answer.user;
  }

  async signOut(client) {
    if (this.token) {
      try { await client.request("/api/auth/logout", { method: "POST" }); } catch (_) { /* gone already */ }
    }
    await this.clear();
  }
}

/** `url` with ?token= for a link opened outside the editor (a file, an image); unchanged without a token. */
function withToken(url, token) {
  if (!token) return url;
  return `${url}${url.includes("?") ? "&" : "?"}token=${encodeURIComponent(token)}`;
}

module.exports = { Session, withToken, TOKEN_KEY, USER_KEY };
