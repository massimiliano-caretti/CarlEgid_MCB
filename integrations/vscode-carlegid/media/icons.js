/**
 * Icons of the chat webview: 16 px line icons in the style of VS Code's codicons (drawn here, so the extension
 * needs no font and no download), coloured with currentColor so they follow the theme; plus CarlEgid's CE mark, the
 * mark of the assistant (same shape and colour as media/carlegid-button.svg).
 */

(function (root) {
  "use strict";

  const svg = (body, viewBox = "0 0 16 16") =>
    `<svg class="icon" viewBox="${viewBox}" width="16" height="16" aria-hidden="true" fill="none" stroke="currentColor"`
    + ` stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round">${body}</svg>`;

  const ICONS = {
    send: svg('<path d="M8 13V3.5M3.8 7.5 8 3.3l4.2 4.2"/>'),
    stop: '<svg class="icon" viewBox="0 0 16 16" width="16" height="16" aria-hidden="true"><rect x="4" y="4" width="8" height="8" rx="1.2" fill="currentColor"/></svg>',
    plus: svg('<path d="M8 3v10M3 8h10"/>'),
    history: svg('<path d="M2.6 8a5.4 5.4 0 1 0 1.6-3.8M2.5 2.8v2.6h2.6"/><path d="M8 5v3.2l2.2 1.4"/>'),
    more: '<svg class="icon" viewBox="0 0 16 16" width="16" height="16" aria-hidden="true" fill="currentColor"><circle cx="3.5" cy="8" r="1.1"/><circle cx="8" cy="8" r="1.1"/><circle cx="12.5" cy="8" r="1.1"/></svg>',
    chevronDown: svg('<path d="m4 6 4 4 4-4"/>'),
    chevronRight: svg('<path d="m6 4 4 4-4 4"/>'),
    // Add context: "@" in a rounded square like the commands' "/" (the owner, 2026-11-28: "@" is the standard of the
    // other tools and of the typed references, framed so it does not read as an e-mail)
    context: svg('<rect x="2" y="2" width="12" height="12" rx="2.5"/><circle cx="8" cy="8" r="1.5"/>'
      + '<path d="M9.5 8v.5a1.1 1.1 0 0 0 2.2 0V8a3.7 3.7 0 1 0-1.5 3"/>'),
    slash: svg('<rect x="2" y="2" width="12" height="12" rx="2.5"/><path d="M9.6 4.6 6.4 11.4"/>'),
    plan: svg('<path d="M6 4h7M6 8h7M6 12h7"/><path d="M2.6 4h.8M2.6 8h.8M2.6 12h.8"/>'),
    edit: svg('<path d="m10.5 2.8 2.7 2.7-7.4 7.4H3.1v-2.7z"/>'),
    copy: svg('<rect x="5.5" y="5.5" width="8" height="8" rx="1.2"/><path d="M10.5 5.5V3.7a1.2 1.2 0 0 0-1.2-1.2H3.7a1.2 1.2 0 0 0-1.2 1.2v5.6a1.2 1.2 0 0 0 1.2 1.2h1.8"/>'),
    check: svg('<path d="m3 8.5 3.2 3.2L13 4.8"/>'),
    close: svg('<path d="m4 4 8 8M12 4l-8 8"/>'),
    trash: svg('<path d="M2.5 4h11M6 4V2.8h4V4M3.8 4l.7 9.2h7l.7-9.2M6.6 6.5v4.5M9.4 6.5v4.5"/>'),
    diff: svg('<path d="M5 2.5v7M2 6h6M10 9.5h4"/><rect x="2" y="11.5" width="12" height="2" rx=".5"/>'),
    search: svg('<circle cx="7" cy="7" r="4.2"/><path d="m10.2 10.2 3.3 3.3"/>'),
    gear: svg('<path d="M2.5 4.5h11M2.5 11.5h11"/><circle cx="10" cy="4.5" r="1.6" fill="var(--vscode-input-background, #313131)"/><circle cx="6" cy="11.5" r="1.6" fill="var(--vscode-input-background, #313131)"/>'),
    globe: svg('<circle cx="8" cy="8" r="5.6"/><path d="M2.4 8h11.2M8 2.4c1.6 1.8 2.3 3.7 2.3 5.6S9.6 11.8 8 13.6C6.4 11.8 5.7 9.9 5.7 8S6.4 4.2 8 2.4z"/>'),
    bookmark: svg('<path d="M4.5 2.5h7v11l-3.5-2.6-3.5 2.6z"/>'),
    bookmarkFilled: '<svg class="icon" viewBox="0 0 16 16" width="16" height="16" aria-hidden="true"><path d="M4.5 2.5h7v11l-3.5-2.6-3.5 2.6z" fill="currentColor" stroke="currentColor" stroke-width="1.2" stroke-linejoin="round"/></svg>',
    mic: svg('<rect x="6" y="2" width="4" height="8" rx="2"/><path d="M3.8 7.6a4.2 4.2 0 0 0 8.4 0M8 11.8V14M6 14h4"/>'),
    openTab: svg('<path d="M9.5 2.5h4v4M13.5 2.5 7.8 8.2"/><path d="M12 9.5v3a1 1 0 0 1-1 1H3.5a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1h3"/>'),
    code: svg('<path d="m5.5 5-3 3 3 3M10.5 5l3 3-3 3M9 3.5 7 12.5"/>'),
    pause: '<svg class="icon" viewBox="0 0 16 16" width="16" height="16" aria-hidden="true" fill="currentColor"><rect x="4.2" y="3.5" width="2.6" height="9" rx=".6"/><rect x="9.2" y="3.5" width="2.6" height="9" rx=".6"/></svg>',
    newChat: svg('<path d="M13.5 8.2a5.3 5.3 0 0 1-7.6 4.8L2.6 13.6l.7-3A5.3 5.3 0 1 1 13.5 8.2z"/><path d="M8 5.6v5M5.5 8.1h5"/>'),
    // The chat box as the browser's (the owner, 2026-11-16): the classic power sign, the paperclip, the small clock
    power: svg('<path d="M8 1.8v5.4"/><path d="M11.8 4.2a5.4 5.4 0 1 1-7.6 0"/>'),
    paperclip: svg('<path d="m13.6 7.4-5.5 5.5a3.4 3.4 0 0 1-4.8-4.8l5.6-5.6a2.2 2.2 0 0 1 3.2 3.2l-5.6 5.5a1.1 1.1 0 0 1-1.6-1.6l5.1-5"/>'),
    clock: svg('<circle cx="8" cy="8" r="5.8"/><path d="M8 4.6V8l2.3 1.4"/>'),
    // "Send it now" of a message queued during a turn (the browser's bolt, interface/js/queued_messages.js)
    bolt: svg('<path d="M9.2 1.8 3.4 9h4.1l-.9 5.2L12.6 7H8.5z"/>'),
    pulse: svg('<path d="M1.8 8.5h2.8l1.6-4 2.6 8 1.7-4h3.7"/>'),
    // The CE mark (media/carlegid-button.svg): a red C and a blue E, as the browser's assets/carlegid.svg
    mark: '<svg class="carlegid-mark" viewBox="0 0 16 16" width="16" height="16" aria-hidden="true">'
      + '<g transform="translate(8,8) scale(0.09)"><path d="M -8 -80 A 80 80 0 0 0 -8 80 V 40 A 40 40 0 0 1 -8 -40 Z" fill="#e11d48"/>'
      + '<mask id="carlegid-mark-cut"><rect x="-100" y="-100" width="200" height="200" fill="#fff"/>'
      + '<rect x="34" y="-34" width="60" height="20" fill="#000"/><rect x="34" y="14" width="60" height="20" fill="#000"/></mask>'
      + '<path d="M 8 -80 A 80 80 0 0 1 8 80 Z" fill="#2563eb" mask="url(#carlegid-mark-cut)"/></g></svg>',
    // The effort pill (the browser's uses Lucide's brain): a simplified brain, two halves and a fold
    brain: svg('<path d="M8 3.2a2 2 0 0 0-3.7-.6 2.4 2.4 0 0 0-1.6 3.5 2.4 2.4 0 0 0 .4 4 2.4 2.4 0 0 0 4.9 1.7z"/><path d="M8 3.2a2 2 0 0 1 3.7-.6 2.4 2.4 0 0 1 1.6 3.5 2.4 2.4 0 0 1-.4 4 2.4 2.4 0 0 1-4.9 1.7z"/><path d="M8 3.2v8.6"/>'),
    camera: svg('<path d="M9.7 2.7H6.3L4.7 4.7H2.7a1.3 1.3 0 0 0-1.3 1.3v6a1.3 1.3 0 0 0 1.3 1.3h10.6a1.3 1.3 0 0 0 1.3-1.3V6a1.3 1.3 0 0 0-1.3-1.3h-2z"/><circle cx="8" cy="8.7" r="2"/>'),
  };

  root.CarlEgidIcons = ICONS;
}(typeof self !== "undefined" ? self : this));
