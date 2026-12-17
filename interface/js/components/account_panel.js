/**
 * Optional account: sign-in, account creation, profile and sign-out.
 *
 * Without signing in CarlEgid works as a "guest". After signing in every user has
 * their own chats, their own memory (CarlEgid knows who they are) and their own instructions.
 * From another device of the network signing in is mandatory (requireLogin).
 */

import { mark, t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { formatTime } from "../utils/dates.js";
import { clear, el, icon } from "../utils/dom.js";
import { ICONS } from "../utils/icons.js";
import { openDialog } from "./dialog.js";
import { showToast } from "./toast.js";
import { userRow } from "./user_menu.js";
import { samePassword, withEye } from "./password_field.js";

// UNS-22: the owner's QR code opens the page with ?invite=<code>; kept for the sign-up form, taken out of the address
const LINK_INVITE = takeLinkInvite();

function takeLinkInvite() {
  try {
    const params = new URLSearchParams(location.search);
    const code = (params.get("invite") || "").slice(0, 64);
    if (code) {
      params.delete("invite");
      const query = params.toString();
      history.replaceState(history.state, "", `${location.pathname}${query ? `?${query}` : ""}${location.hash}`);
    }
    return code;
  } catch { return ""; }
}

const OIDC_PENDING = "carlegid.oidcPending";

/** FEAT-20: back from the identity provider (?code&state with our pending mark): the session, then a fresh start. */
export async function completeOidcSignIn(client) {
  const params = new URLSearchParams(location.search);
  let pending = null;
  try { pending = sessionStorage.getItem(OIDC_PENDING); sessionStorage.removeItem(OIDC_PENDING); } catch { /* none */ }
  if (!pending || !params.has("state")) return;
  history.replaceState(null, "", location.pathname + location.hash);     // the code never stays in the address bar
  try {
    const result = await client.request("/api/auth/oidc/complete", { method: "POST", body: {
      state: params.get("state"), code: params.get("code") || "", error: params.get("error") || "" } });
    client.setToken(result.token);
    location.reload();
  } catch (error) {
    showToast(error.message, { error: true });
  }
}

/** FEAT-20: to the identity provider (link: the signed-in account links its identity). */
async function startOidc(client, link = false) {
  try {
    const { authorization_url: url } = await client.request("/api/auth/oidc/start", { method: "POST", body: { origin: location.origin, link } });
    sessionStorage.setItem(OIDC_PENDING, "1");
    location.assign(url);
  } catch (error) {
    showToast(error.message, { error: true });
  }
}

export class AccountPanel {
  /**
   * @param {EngineClient} client
   * @param {Function} onAccountChanged called after sign-in/sign-out (reloads chats and memory)
   */
  constructor(client, onAccountChanged) {
    this.client = client;
    this.onAccountChanged = onAccountChanged;
    this.root = document.getElementById("account-area");
    appState.on("user", () => this.render());
  }

  /** Checks the saved token at startup (when it has expired the user is a guest again). */
  async restoreSession() {
    if (!this.client.token) return;
    try {
      const { user } = await this.client.me();
      if (!user) this.client.setToken(null);
      appState.set({ user });
    } catch (_) {
      appState.set({ user: null });
    }
  }

  /** The user row at the bottom of the sidebar; its menu has the account, Settings, language and theme (user_menu.js). */
  render() {
    clear(this.root);
    this.root.append(userRow(appState.get("user"), {
      onProfile: () => this.openProfile(), onSignIn: () => this.openLogin(), onSignOut: () => this.logout(),
    }));
  }

  /** Connection from the network: the sign-in dialog does not close until the user has signed in. */
  requireLogin() {
    return new Promise((resolve) => {
      this.pendingLogin = resolve;
      this.openLogin(LINK_INVITE && appState.get("config")?.access?.registration !== false ? "register" : "login");
    });
  }

  // ------------------------------------------------------------ sign-in / registration
  openLogin(mode = "login") {
    const required = Boolean(this.pendingLogin);
    const access = appState.get("config")?.access || {};
    const canRegister = access.registration !== false;
    const { close, body, footer } = openDialog({ title: mode === "login" ? t("Sign in to CarlEgid") : t("Create an account"), closable: !required });
    const username = el("input", { autocomplete: "username", placeholder: t("user name") });
    const password = el("input", { type: "password", autocomplete: mode === "login" ? "current-password" : "new-password", placeholder: t("password") });
    // a new password is written twice (the owner, 2026-11-06), every password has its eye
    const again = el("input", { type: "password", autocomplete: "new-password", placeholder: t("the same password again") });
    const displayName = el("input", { placeholder: t("What you want to be called (optional)") });
    // his gender, chosen at sign-up (the owner, 2026-11-06): the colour of his circle
    const genders = genderChoice(null);
    // Two-step sign-in: shown only after the password has been accepted for an account that uses it
    const code = el("input", { inputmode: "numeric", autocomplete: "one-time-code", placeholder: "123456", maxlength: "7" });
    const codeField = el("label.form-field", { hidden: true }, [t("Code from your authenticator app"), code]);
    const error = el("p.error-box", { hidden: true });
    // from the network: the owner's invite code (needed when he asks for one), filled in from his QR code
    const invite = el("input", { autocomplete: "off", spellcheck: false, placeholder: "XXXX-XXXX-XXXX-XXXX", value: LINK_INVITE });
    const inviteField = mode === "register" && !access.local
      ? el("label.form-field", {}, [access.invite_required ? t("Invite code from the owner") : t("Invite code (if the owner gave you one)"), invite])
      : null;

    // SEC-16b: on this computer, but not opened by its launcher (server.local_owner_proof): how to be its owner again
    const intro = access.local_proof_missing
      ? t("You are on this computer, but CarlEgid was not opened with its launcher: open it with open_carlegid.sh, start_carlegid.sh or carlegid open to use it as its owner, or sign in with your account.")
      : required
      ? (access.local ? t("To use CarlEgid sign in with your account, or create one: your chats and memory are yours.")
        : t("You are connecting from another device: sign in with your account. Chats, memory and files stay personal."))
      : t("The account is optional: it lets you have personal chats, memory and instructions. Everything stays on your computer.");
    body.append(
      el("p.muted", { text: intro }),
      el("div.form-grid", {}, [
        el("label.form-field", {}, [t("User name"), username]),
        mode === "register" ? el("label.form-field", {}, [t("Display name"), displayName]) : null,
        mode === "register" ? el("div.form-field", {}, [t("Gender"), genders.element]) : null,
        el("label.form-field", {}, [t("Password"), withEye(password)]),
        mode === "register" ? el("label.form-field", {}, [t("Repeat the password"), withEye(again)]) : null,
        inviteField,
        codeField,
      ]),
      error,
    );
    const submit = async () => {
      error.hidden = true;
      if (mode === "register" && !genders.value()) {
        error.textContent = t("Choose masculine, feminine or neutral");
        error.hidden = false;
        return;
      }
      if (mode === "register" && !samePassword(password.value, again.value)) {
        error.textContent = t("The two passwords are not the same: write it again");
        error.hidden = false;
        again.focus();
        return;
      }
      try {
        const result = mode === "login"
          ? await this.client.login(username.value.trim(), password.value, code.value.trim() || null)
          : await this.client.register(username.value.trim(), password.value, displayName.value.trim() || null,
            genders.value(), inviteField ? invite.value.trim() || null : null);
        if (result.totp_required) {
          codeField.hidden = false;
          code.focus();
          return;
        }
        this.client.setToken(result.token);
        appState.set({ user: result.user });
        close();
        showToast(t("Hello {name}!", { name: result.user.display_name }));
        if (this.pendingLogin) {
          const resolve = this.pendingLogin;
          this.pendingLogin = null;
          resolve();
        } else {
          await this.onAccountChanged();
        }
      } catch (exc) {
        error.textContent = exc.message;
        error.hidden = false;
      }
    };
    [username, password, again, displayName, invite, code].forEach((input) => input.addEventListener("keydown", (event) => { if (event.key === "Enter") submit(); }));
    footer.append(
      canRegister || mode === "register" ? el("button.button", {
        text: mode === "login" ? t("No account yet? Create one") : t("Already have an account? Sign in"),
        onclick: () => { close(); this.openLogin(mode === "login" ? "register" : "login"); },
      }) : el("span.muted", { text: t("For a new account ask the owner of CarlEgid") }),
      ...(access.oidc?.enabled && mode === "login" ? [el("button.button", { text: t("Sign in with {provider}", { provider: access.oidc.label }), onclick: () => startOidc(this.client) })] : []),
      el("button.button.primary", { text: mode === "login" ? t("Sign in") : t("Create account"), onclick: submit }),
    );
    username.focus();
  }

  // ------------------------------------------------------------ profile
  openProfile() {
    const user = appState.get("user");
    const { close, body, footer } = openDialog({ title: t("Your profile") });
    const displayName = el("input", { value: user.display_name });
    const profileGenders = genderChoice(user.gender || null);
    const currentPassword = el("input", { type: "password", autocomplete: "current-password", placeholder: t("only to change the password") });
    const newPassword = el("input", { type: "password", autocomplete: "new-password", placeholder: t("new password (optional)") });
    const newAgain = el("input", { type: "password", autocomplete: "new-password", placeholder: t("the same password again") });
    body.append(
      el("p.muted", { text: t("User @{username}. Your chats, your memory and your instructions are separate from those of the other users and of the guest.", { username: user.username }) }),
      el("div.form-grid", {}, [
        el("label.form-field", {}, [t("Display name"), displayName]),
        el("div.form-field", {}, [t("Gender"), profileGenders.element]),
        el("div.form-row", {}, [
          el("label.form-field", {}, [t("Current password"), withEye(currentPassword)]),
          el("label.form-field", {}, [t("New password"), withEye(newPassword)]),
          el("label.form-field", {}, [t("Repeat the password"), withEye(newAgain)]),
        ]),
      ]),
    );
    const security = el("div");
    body.append(security);
    this.renderSecurity(security);
    const oidc = appState.get("config")?.access?.oidc;
    if (oidc?.enabled) {   // FEAT-20: the identity provider's sign-in, linked to this account
      body.append(el("h3", { text: t("Company account") }),
        el("p.muted", { text: t("Link your {provider} account: then you can sign in here with it too.", { provider: oidc.label }) }),
        el("button.button.small", { text: t("Link my {provider} account", { provider: oidc.label }), onclick: () => startOidc(this.client, true) }));
    }
    footer.append(
      el("button.button.danger", { onclick: async () => { close(); await this.logout(); } }, [icon(ICONS.close), t("Sign out")]),
      el("button.button.primary", {
        text: t("Save"),
        onclick: async () => {
          if (newPassword.value && !samePassword(newPassword.value, newAgain.value)) {
            showToast(t("The two passwords are not the same: write it again"), { error: true });
            newAgain.focus();
            return;
          }
          try {
            const { user: updated } = await this.client.updateProfile({
              display_name: displayName.value.trim() || null, gender: profileGenders.value() || null,
              current_password: currentPassword.value || null,
              new_password: newPassword.value || null,
            });
            appState.set({ user: updated });
            close();
            showToast(t("Profile updated"));
          } catch (exc) {
            showToast(exc.message, { error: true });
          }
        },
      }),
    );
  }

  // ------------------------------------------------------------ security: two-step sign-in and devices
  async renderSecurity(section) {
    const user = appState.get("user");
    const twoStep = el("div");
    const devices = el("div");
    section.replaceChildren(el("h3", { text: t("Two-step sign-in") }), twoStep, el("h3", { text: t("Signed-in devices") }), devices);

    if (user.totp_enabled) {
      const password = el("input", { type: "password", autocomplete: "current-password", placeholder: t("Your password") });
      twoStep.append(
        el("p.muted", { text: t("Active: signing in asks for the password and a code from your authenticator app.") }),
        el("div.form-row", {}, [password, el("button.button.small.danger", {
          text: t("Turn off"),
          onclick: async () => {
            try {
              const { user: updated } = await this.client.totpDisable(password.value);
              appState.set({ user: updated });
              showToast(t("Two-step sign-in turned off"));
              this.renderSecurity(section);
            } catch (error) { showToast(error.message, { error: true }); }
          },
        })]),
      );
    } else {
      twoStep.append(
        el("p.muted", { text: t("Adds a second check when signing in: a 6-digit code from an authenticator app on your phone (Google Authenticator, Aegis, Authy...). Recommended for administrator accounts.") }),
        el("button.button.small", { text: t("Set up two-step sign-in"), onclick: () => this.setupTwoStep(twoStep, section) }),
      );
    }

    try {
      const sessions = await this.client.sessions();
      sessions.forEach((session) => devices.append(el("div.memory-item", {}, [el("div.memory-item-header", {}, [
        el("span.memory-item-name", { text: describeDevice(session.user_agent) + (session.current ? ` (${t("this device")})` : "") }),
        el("span.muted", { text: `${session.address || ""} · ${t("last used")} ${formatTime(session.last_seen)}` }),
        session.current ? null : el("div.memory-item-actions", {}, [el("button.button.small", {
          text: t("Sign out"),
          onclick: async () => {
            try { await this.client.revokeSession(session.id); } catch (error) { showToast(error.message, { error: true }); return; }
            this.renderSecurity(section);
          },
        })]),
      ])])));
      if (sessions.length > 1) {
        devices.append(el("button.button.small.danger", {
          text: t("Sign out all the other devices"),
          onclick: async () => {
            try { await this.client.revokeOtherSessions(); } catch (error) { showToast(error.message, { error: true }); return; }
            showToast(t("The other devices were signed out"));
            this.renderSecurity(section);
          },
        }));
      }
    } catch (error) {
      devices.append(el("p.error-box", { text: error.message }));
    }
  }

  /** Shows the QR code to scan and asks for the first code, which proves the app is set up correctly. */
  async setupTwoStep(host, section) {
    let setup;
    try { setup = await this.client.totpSetup(); } catch (error) { showToast(error.message, { error: true }); return; }
    const code = el("input", { inputmode: "numeric", placeholder: "123456", maxlength: "7" });
    const qr = el("div.totp-qr");
    qr.innerHTML = setup.qr_svg;                         // SVG generated by the engine from the secret
    host.replaceChildren(
      el("p", { text: t("1. Scan this code with your authenticator app (or type the key by hand).") }),
      qr,
      el("code.totp-secret", { text: setup.secret }),
      el("p", { text: t("2. Type the 6-digit code shown by the app.") }),
      el("div.form-row", {}, [code, el("button.button.primary.small", {
        text: t("Activate"),
        onclick: async () => {
          try {
            const { user: updated } = await this.client.totpEnable(code.value.trim());
            appState.set({ user: updated });
            showToast(t("Two-step sign-in is active"));
            this.renderSecurity(section);
          } catch (error) { showToast(error.message, { error: true }); }
        },
      })]),
    );
    code.focus();
  }

  async logout() {
    try { await this.client.logout(); } catch (_) { /* session already expired */ }
    this.client.setToken(null);
    appState.set({ user: null });
    if (appState.get("config")?.access?.login_required) {
      location.reload();                  // from the network: back to the sign-in screen
      return;
    }
    showToast(t("You signed out: you are now using CarlEgid as a guest"));
    await this.onAccountChanged();
  }
}

/** Short description of a browser from its user-agent string ("Chrome on Android"). */
function describeDevice(userAgent) {
  const browser = /Edg\//.test(userAgent) ? "Edge" : /Firefox\//.test(userAgent) ? "Firefox" : /Chrome\//.test(userAgent) ? "Chrome"
    : /Safari\//.test(userAgent) ? "Safari" : /Code\//.test(userAgent) ? "VS Code" : t("Browser");
  const system = /Android/.test(userAgent) ? "Android" : /iPhone|iPad/.test(userAgent) ? "iOS" : /Windows/.test(userAgent) ? "Windows"
    : /Mac OS/.test(userAgent) ? "macOS" : /Linux/.test(userAgent) ? "Linux" : "";
  return system ? `${browser} · ${system}` : browser;
}


const GENDER_CHOICES = { masculine: mark("Masculine"), feminine: mark("Feminine"), neutral: mark("Neutral") };

/** Three radio buttons (masculine, feminine, neutral); value() is the chosen one ("" none). */
function genderChoice(current) {
  const name = `user-gender-${Math.random().toString(36).slice(2, 8)}`;
  const element = el("div.person-genders", {}, Object.entries(GENDER_CHOICES).map(([value, label]) => el("label", {}, [
    el("input", { type: "radio", name, value, checked: value === current }), el("span", { text: t(label) })])));
  return { element, value: () => element.querySelector("input:checked")?.value || "" };
}
