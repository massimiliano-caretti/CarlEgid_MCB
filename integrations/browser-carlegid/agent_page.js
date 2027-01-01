/**
 * Runs INSIDE a tab CarlEgid may use (injected by agent_control.js with scripting.executeScript, only while the user
 * switched "Let CarlEgid use this browser" on, only in a tab CarlEgid opened or the user shared).
 *
 *   snapshot(maxElements, maxText)  the interactive elements with stable refs ("e5", written into the element), their
 *                                   role, name, form and value, and the visible text. Password, payment-card and
 *                                   one-time-code fields are NEVER read: their value is not even looked at
 *   act(ref, action, value, confirmed)
 *                                   click / type / select / press on an element of the snapshot. Anything that would
 *                                   submit, send, buy, pay or log in, and any typing into a secret field, runs only
 *                                   with confirmed=true (CarlEgid sends it after the user's explicit confirmation);
 *                                   otherwise it answers {needs_confirmation}
 *   commitKind(el), secretKind(el)  the extension's own reading of an element (the engine decides first; this is the
 *                                   second check, on the live page, "when unsure, ask")
 *   watchConsole(), readConsole()   self-contained functions run in the page's own world: its console errors
 *
 * Classic script; exported for the node tests (module.exports).
 */

(function () {
  if (globalThis.CarlEgidAgentPage) return;           // injected again in the same page: the refs keep counting

  // ------------------------------------------------------------------------------------------------------------ //
  // Reading the elements: secrets and committing actions
  // ------------------------------------------------------------------------------------------------------------ //

  const SELECTOR = "a[href], button, input, select, textarea, summary, [onclick], [contenteditable=\"\"], " +
    "[contenteditable=\"true\"], [role=button], [role=link], [role=checkbox], [role=radio], [role=tab], " +
    "[role=menuitem], [role=option], [role=switch], [role=combobox], [role=textbox]";
  const REF = /^e\d{1,6}$/;
  const SECRET_AUTOCOMPLETE = {
    "current-password": "password", "new-password": "password", "one-time-code": "one-time code",
    "cc-number": "payment card", "cc-csc": "payment card", "cc-exp": "payment card", "cc-exp-month": "payment card",
    "cc-exp-year": "payment card",
  };
  const SECRET_HINTS = [
    ["one-time code", /\botp\b|one.?time|verification.?code|\b2fa\b|two.?factor|codice.?di.?verifica|验证码|認証コード/i],
    ["payment card", /card.?(number|num|no\b)|cardnumber|\bcc.?(num|csc|cvc|exp)|credit.?card|\bcvv|\bcvc|\bcsc\b|security.?code|numero.?carta|tarjeta|kartennummer|cart[ãa]o|номер.?карты|卡号|カード番号/i],
    ["bank account", /\biban\b|account.?number|routing.?number|conto.?corrente|kontonummer|口座番号/i],
    ["password", /passw|kennwort|mot.?de.?passe|contrase|senha|пароль|密码|パスワード|\bpin\b|passcode/i],
  ];
  // The first matching kind names the confirmation (the engine's word lists are the complete ones)
  const COMMIT_WORDS = [
    ["purchase", /\b(buy|purchase|pay|checkout|check out|place order|order now|subscribe|donate|acquista|compra|paga|ordina|acheter|payer|commander|comprar|pagar|kaufen|bezahlen|bestellen)\b|купить|оплатить|购买|支付|購入|注文/i],
    ["booking", /\b(book|reserve|prenota|réserver|reservar|buchen)\b|予約|预订/i],
    ["delete", /\b(delete|remove|elimina|cancella|supprimer|eliminar|löschen)\b|удалить|删除|削除/i],
    ["login", /\b(log ?in|sign ?in|sign ?up|register|log ?out|sign ?out|accedi|registrati|esci|connexion|se connecter|anmelden|einloggen)\b|войти|登录|ログイン/i],
    ["send", /\b(send|post|publish|reply|tweet|submit|invia|pubblica|rispondi|envoyer|publier|enviar|publicar|senden|absenden)\b|отправить|发送|送信/i],
  ];
  const SENSITIVE_PAGE = /checkout|payment|\bpay\b|billing|\bcart\b|basket|\blog-?in\b|sign-?in|sign-?up|register|account|password|\bauth|\bbank|wallet|cassa|pagament|carrello|accedi|paiement|panier|connexion|pago|carrito|kasse|zahlung|konto/i;
  const LOGOUT = /out\b|esci|disconnet|déconnex|abmelden|выйти|退出|ログアウト/i;

  const clean = (text) => String(text || "").replace(/\s+/g, " ").trim().slice(0, 100);
  const tagOf = (el) => String(el.tagName || "").toLowerCase();
  const typeOf = (el) => String(el.getAttribute("type") || "").toLowerCase();
  const formOf = (el) => el.form || (el.closest ? el.closest("form") : null);

  function labelOf(el) {
    const aria = el.getAttribute("aria-label");
    if (aria) return aria;
    const by = el.getAttribute("aria-labelledby");
    if (by) return by.split(/\s+/).map((id) => (document.getElementById(id) || {}).innerText || "").join(" ");
    if (el.labels && el.labels.length) return el.labels[0].innerText;
    const wrapping = el.closest ? el.closest("label") : null;
    return wrapping ? wrapping.innerText : "";
  }

  /** "password" | "payment card" | "bank account" | "one-time code" | "" : read from the attributes, never the value. */
  function secretKind(el) {
    const tag = tagOf(el);
    if (tag !== "input" && tag !== "textarea" && !el.isContentEditable) return "";
    if (typeOf(el) === "password") return "password";
    for (const token of String(el.getAttribute("autocomplete") || "").toLowerCase().split(/\s+/)) {
      if (SECRET_AUTOCOMPLETE[token]) return SECRET_AUTOCOMPLETE[token];
    }
    const text = [labelOf(el), el.getAttribute("name"), el.id, el.getAttribute("placeholder")].join(" ");
    for (const [kind, pattern] of SECRET_HINTS) if (pattern.test(text)) return kind;
    return "";
  }

  function wordsKind(text) {
    for (const [kind, pattern] of COMMIT_WORDS) if (text && pattern.test(text)) return kind;
    return "";
  }

  function fieldsOf(form) {
    return form && form.querySelectorAll ? Array.from(form.querySelectorAll("input, textarea, select")) : [];
  }

  function isSearchForm(form) {
    if (!form) return false;
    const method = String(form.getAttribute("method") || "get").toLowerCase();
    if (method !== "get") return false;
    const fields = fieldsOf(form);
    if (fields.some((field) => secretKind(field))) return false;
    return (form.getAttribute("role") || "") === "search" || fields.some((field) => typeOf(field) === "search"
      || ["q", "query", "search", "s", "k", "keyword", "keywords", "term"].includes(String(field.getAttribute("name") || "").toLowerCase()));
  }

  /** What submitting this form would do: login (a password field), purchase (a card field), submit... "" = a search. */
  function formKind(form) {
    if (!form || isSearchForm(form)) return "";
    const fields = fieldsOf(form);
    if (fields.some((field) => secretKind(field) === "password")) return "login";
    if (fields.some((field) => ["payment card", "bank account"].includes(secretKind(field)))) return "purchase";
    return wordsKind(String(form.getAttribute("action") || "").replace(/[/_-]/g, " ")) || "submit";
  }

  function submitsForm(el) {
    const tag = tagOf(el);
    if (!formOf(el)) return false;
    if (tag === "button") return ["", "submit"].includes(typeOf(el));
    return tag === "input" && ["submit", "image"].includes(typeOf(el));
  }

  function sensitivePage() {
    return SENSITIVE_PAGE.test(`${location.href} ${document.title}`);
  }

  /** What a click on this element would commit ("" = nothing): when unsure on a sensitive page, "submit". */
  function commitKind(el) {
    const tag = tagOf(el);
    const type = typeOf(el);
    if (["select", "textarea"].includes(tag) || (tag === "input" && !["submit", "button", "reset", "image"].includes(type))) return "";
    const text = [el.getAttribute("aria-label"), el.innerText, tag === "input" ? el.value : "", el.getAttribute("title"),
      el.getAttribute("name"), el.id].filter(Boolean).join(" ");
    const kind = wordsKind(text);
    if (tag === "a" && (el.getAttribute("role") || "") !== "button") {
      if (["purchase", "delete", "booking"].includes(kind) || (kind === "login" && LOGOUT.test(text))) return kind;
      return /log-?out|sign-?out|delete|unsubscribe|checkout|\/pay\b|\/payment|\/order|\/purchase|\/buy\b/i.test(el.href || "") ? kind || "submit" : "";
    }
    if (kind) return kind;
    if (submitsForm(el)) return formKind(formOf(el));
    const button = tag === "button" || ["button", "menuitem", "switch"].includes(el.getAttribute("role") || "")
      || (tag === "input" && ["submit", "button", "image"].includes(type));
    return button && sensitivePage() ? "submit" : "";
  }

  // ------------------------------------------------------------------------------------------------------------ //
  // The snapshot
  // ------------------------------------------------------------------------------------------------------------ //

  function visible(el) {
    if (typeOf(el) === "hidden") return false;
    const box = el.getBoundingClientRect();
    if (box.width === 0 && box.height === 0) return false;
    const style = getComputedStyle(el);
    return style.visibility !== "hidden" && style.display !== "none";
  }

  let refs = 0;
  let forms = 0;

  function formRef(form) {
    if (!form) return "";
    if (!form.dataset.carlegidForm) form.dataset.carlegidForm = `f${++forms}`;
    return form.dataset.carlegidForm;
  }

  function describe(el) {
    if (!el.dataset.carlegidRef) el.dataset.carlegidRef = `e${++refs}`;
    const tag = tagOf(el);
    const type = typeOf(el);
    const form = formOf(el);
    let name = "";
    if (tag === "input" && ["submit", "button", "reset"].includes(type)) name = el.value || type;
    else if (tag === "input" && type === "image") name = el.getAttribute("alt") || "image";
    else if (!["input", "select", "textarea"].includes(tag)) name = el.innerText || "";
    const secret = secretKind(el);
    const item = {
      ref: el.dataset.carlegidRef, tag, type, role: el.getAttribute("role") || "",
      name: clean(el.getAttribute("aria-label") || name || el.getAttribute("title") || ""),
      label: clean(labelOf(el)), placeholder: clean(el.getAttribute("placeholder")),
      field_name: clean(el.getAttribute("name") || el.id || ""), autocomplete: clean(el.getAttribute("autocomplete")),
      href: tag === "a" ? String(el.href || "") : "", form: formRef(form),
      form_action: form && form.getAttribute("action") ? String(form.action || "") : "",
      form_method: form ? String(form.getAttribute("method") || "get").toLowerCase() : "",
      disabled: !!el.disabled, checked: ["checkbox", "radio"].includes(type) ? !!el.checked : null,
      value: "", options: [], commit: "",
    };
    if (secret) {
      item.value = "";                                // never read: not even whether it is filled
    } else if (tag === "select") {
      item.options = Array.from(el.options || []).slice(0, 25).map((option) => clean(option.text));
      item.value = clean(el.selectedOptions && el.selectedOptions[0] ? el.selectedOptions[0].text : "");
    } else if (tag === "textarea" || (tag === "input" && !["submit", "button", "reset", "image", "checkbox", "radio", "file"].includes(type))) {
      item.value = clean(el.value);
    } else if (el.isContentEditable) {
      item.value = clean(el.innerText);
    } else {
      item.commit = commitKind(el);
    }
    return item;
  }

  function snapshot(maxElements, maxText) {
    const elements = [];
    let total = 0;
    for (const el of document.querySelectorAll(SELECTOR)) {
      if (!visible(el)) continue;
      total++;
      if (elements.length < (maxElements || 80)) elements.push(describe(el));
    }
    const text = document.body ? String(document.body.innerText || "") : "";
    return { url: location.href, title: document.title, elements, total, text: text.slice(0, maxText || 3000), text_length: text.length };
  }

  // ------------------------------------------------------------------------------------------------------------ //
  // Acting on an element
  // ------------------------------------------------------------------------------------------------------------ //

  function fire(el, name) {
    el.dispatchEvent(new Event(name, { bubbles: true }));
  }

  function setValue(el, value) {
    if (el.isContentEditable && tagOf(el) !== "input" && tagOf(el) !== "textarea") {
      el.textContent = value;
    } else {
      // the native setter: pages built with React and similar frameworks see the change
      const proto = Object.getPrototypeOf(el);
      const setter = proto && Object.getOwnPropertyDescriptor(proto, "value");
      if (setter && setter.set) setter.set.call(el, value); else el.value = value;
    }
    fire(el, "input");
    fire(el, "change");
  }

  function needs(kind, what) {
    return { needs_confirmation: kind, reason: `${what} needs the user's confirmation (${kind})` };
  }

  function act(ref, action, value, confirmed) {
    if (!REF.test(String(ref || ""))) return { error: `invalid ref ${ref}: use a ref such as e5 from the latest snapshot` };
    const el = document.querySelector(`[data-carlegid-ref="${ref}"]`);
    if (!el) return { error: `no element ${ref} on the page any more: take a new snapshot` };
    if (action === "click") {
      const kind = commitKind(el);
      if (kind && !confirmed) return needs(kind, `clicking ${ref}`);
      if (el.scrollIntoView) el.scrollIntoView({ block: "center" });
      el.click();
      return { ok: true };
    }
    if (action === "type") {
      const secret = secretKind(el);
      if (secret && !confirmed) return needs(secret, `typing into ${ref}`);
      if (el.focus) el.focus();
      setValue(el, String(value || ""));
      return { ok: true };
    }
    if (action === "select") {
      if (tagOf(el) !== "select") return { error: `${ref} is not a drop-down` };
      const wanted = String(value || "").trim().toLowerCase();
      const options = Array.from(el.options || []);
      const index = options.findIndex((option) => clean(option.text).toLowerCase() === wanted || String(option.value).toLowerCase() === wanted);
      if (index < 0) return { error: `no option "${value}" in ${ref}` };
      el.selectedIndex = index;
      fire(el, "input");
      fire(el, "change");
      return { ok: true, chosen: clean(options[index].text) };
    }
    if (action === "press") {
      const key = String(value || "");
      const enter = /^(enter|return|numpadenter)$/i.test(key.split("+").pop());
      const form = formOf(el);
      if (enter && form && tagOf(el) !== "textarea") {
        const kind = formKind(form);
        if (kind && !confirmed) return needs(kind, `Enter in ${ref}`);
        if (kind || isSearchForm(form)) {
          if (form.requestSubmit) form.requestSubmit(); else form.submit();
          return { ok: true };
        }
      }
      for (const name of ["keydown", "keyup"]) el.dispatchEvent(new KeyboardEvent(name, { key, bubbles: true }));
      return { ok: true };
    }
    return { error: `unknown action ${action}` };
  }

  // ------------------------------------------------------------------------------------------------------------ //
  // Console errors (self-contained: run in the page's own world)
  // ------------------------------------------------------------------------------------------------------------ //

  function watchConsole() {
    if (window.__carlegidConsole) return true;
    const log = (window.__carlegidConsole = []);
    const keep = (text) => { log.push(String(text).slice(0, 500)); if (log.length > 50) log.shift(); };
    const original = console.error;
    console.error = function (...args) { keep(args.map((arg) => String(arg)).join(" ")); return original.apply(this, args); };
    window.addEventListener("error", (event) => keep(`${event.message} (${event.filename}:${event.lineno})`));
    window.addEventListener("unhandledrejection", (event) => keep(`Unhandled promise rejection: ${event.reason}`));
    return true;
  }

  function readConsole() {
    return (window.__carlegidConsole || []).slice(-50);
  }

  const exported = { snapshot, act, commitKind, secretKind, watchConsole, readConsole };
  globalThis.CarlEgidAgentPage = exported;
  if (typeof module !== "undefined" && module.exports) module.exports = exported;
})();
