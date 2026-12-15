// @ts-check
/**
 * The installable app (PWA, RG-11): the service worker's registration, and the address a share from the phone lands
 * on, #/share/<id> (service-worker.js keeps what was shared; share_inbox.js, loaded only then, shows it).
 * The manifest's shortcuts need nothing here: #/command/new and #/command/todo are main.js's hash commands, and
 * #/artifacts is the Showcase's own address (artifacts_sidebar.js).
 */

export const SHARE_HASH_PATTERN = /^#\/share\/([a-z0-9]{1,12}-[a-z0-9]{1,12}|unavailable)\/?$/;

/** The service worker lets the interface be opened as an application (not essential: errors are ignored). */
export function registerAppWorker() {
  if ("serviceWorker" in navigator) navigator.serviceWorker.register("service-worker.js").catch(() => { /* not essential */ });
}

/**
 * After the start-up and the sign-in: a shared item named by the address is shown (now, and when the address changes).
 * @param {{ newChat: () => Promise<any>, composer: any, runtime: { share_target?: boolean } }} context
 */
export function startInstallableApp(context) {
  const show = () => {
    const match = location.hash.match(SHARE_HASH_PATTERN);
    if (match) import("./share_inbox.js").then((module) => module.showSharedItem(match[1], context)).catch(() => {});
  };
  show();
  window.addEventListener("hashchange", show);
}
