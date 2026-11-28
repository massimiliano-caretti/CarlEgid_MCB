// @ts-check
/**
 * The user's own wallpaper (UNS-20): a picture of this computer, scaled down in the browser (at most 2560 pixels on
 * its long side, WebP) before it is sent, so the engine keeps a few hundred kilobytes instead of a camera's megabytes
 * and every later start loads little. PUT / DELETE /api/appearance/picture; a replaced or removed picture goes to
 * CarlEgid's Trash. The engine checks the picture by its bytes (PNG, JPEG, WebP, GIF).
 */

import { t } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { appearanceClient } from "../state/appearance.js";
import { el } from "../utils/dom.js";
import { canKeep, pictureChanged } from "./appearance_sync.js";
import { confirmDialog } from "./dialog.js";
import { showToast } from "./toast.js";

export const LONG_SIDE = 2560;
export const ACCEPTED = "image/png,image/jpeg,image/webp,image/gif";
const QUALITY = 0.86;

/** The size a picture is scaled to (never enlarged). @param {number} width @param {number} height */
export function scaledSize(width, height, longSide = LONG_SIDE) {
  const ratio = Math.min(1, longSide / Math.max(width, height, 1));
  return { width: Math.max(1, Math.round(width * ratio)), height: Math.max(1, Math.round(height * ratio)) };
}

/** The picture scaled down as WebP (the original when the browser cannot, or when it is already smaller). @param {Blob} file */
export async function shrinkPicture(file) {
  if (typeof createImageBitmap !== "function") return file;
  try {
    const bitmap = await createImageBitmap(file);
    const size = scaledSize(bitmap.width, bitmap.height);
    const canvas = Object.assign(document.createElement("canvas"), size);
    canvas.getContext("2d")?.drawImage(bitmap, 0, 0, size.width, size.height);
    bitmap.close?.();
    const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/webp", QUALITY));
    return blob && /** @type {Blob} */ (blob).size < file.size ? /** @type {Blob} */ (blob) : file;
  } catch (_) {
    return file;                                      // not readable here: the engine says whether it is a picture
  }
}

/** Sends the picture and makes it the wallpaper. @param {Blob} file */
export async function uploadPicture(file) {
  const client = appearanceClient();
  if (!client) return null;
  const picture = await shrinkPicture(file);
  const form = new FormData();
  form.append("picture", picture, picture.type === "image/webp" ? "wallpaper.webp" : "wallpaper");
  try {
    const view = await client.request("/api/appearance/picture", { method: "PUT", body: form });
    appState.setPreference("wallpaper", "picture");
    await pictureChanged(view);
    showToast(t("Your picture is the wallpaper"));
    return view;
  } catch (error) {
    showToast(error.message, { error: true });
    return null;
  }
}

/** Moves the picture to the Trash, after asking. */
export async function removePicture() {
  const client = appearanceClient();
  if (!client || !(await confirmDialog(t("Remove your picture?"), t("It goes to CarlEgid's Trash, where it can be restored."), t("Remove")))) return null;
  try {
    const view = await client.request("/api/appearance/picture", { method: "DELETE" });
    if (appState.get("preferences").wallpaper === "picture") appState.setPreference("wallpaper", "none");
    await pictureChanged(view);
    return view;
  } catch (error) {
    showToast(error.message, { error: true });
    return null;
  }
}

/**
 * The buttons under the wallpapers: choose a picture, remove it (a guest from the network keeps none).
 * @param {boolean} hasPicture @param {(has: boolean) => void} [onChange]
 */
export function pictureControls(hasPicture, onChange = () => {}) {
  if (!canKeep()) return el("p.muted", { text: t("Sign in to use a picture of your own as the wallpaper.") });
  const input = el("input", { type: "file", accept: ACCEPTED, hidden: true, "aria-label": t("Choose a picture…") });
  input.addEventListener("change", async () => {
    const file = /** @type {HTMLInputElement} */ (input).files?.[0];
    if (file && (await uploadPicture(file))) onChange(true);
    /** @type {HTMLInputElement} */ (input).value = "";
  });
  return el("div.look-picture", {}, [
    input,
    el("button.button", { type: "button", text: t("Choose a picture…"), onclick: () => input.click() }),
    hasPicture ? el("button.button", { type: "button", text: t("Remove the picture"),
      onclick: async () => { if (await removePicture()) onChange(false); } }) : null,
    el("span.muted", { text: t("Scaled to 2560 pixels and kept only for you.") }),
  ]);
}
