/**
 * The chat bar's round icon and the model's state (the owner, 2026-11-16): the continuous voice conversation button
 * shows the CarlEgid mark in a round icon, and whether a model is loaded (the Model pill, model_pill.js). With no
 * model loaded the page carries `model-unloaded`: every icon of the row turns grey (the owner, 2026-11-16, evening).
 */

import { CARLEGID_FACE } from "../utils/icons.js";

const state = { modelOn: null };

function draw() {
  if (typeof document !== "undefined" && document.body?.classList) {
    document.body.classList.toggle("model-unloaded", state.modelOn === false);
    document.body.classList.toggle("model-loaded", state.modelOn === true);   // the face in colour only then
  }
}

/** The Model pill's state: true loaded or in use, false none loaded, null unknown (hidden: never greyed). */
export function setModelLoaded(on) {
  const value = on === null || on === undefined ? null : Boolean(on);
  if (value === state.modelOn) return;
  state.modelOn = value;
  draw();
}

/** The round CarlEgid mark (the voice conversation button's icon). */
export function faceImage(className = "voice-face") {
  const image = document.createElement("img");
  image.className = className;
  image.setAttribute("src", CARLEGID_FACE);
  image.setAttribute("alt", "");
  image.setAttribute("aria-hidden", "true");
  image.setAttribute("draggable", "false");
  image.dataset.who = "carlegid";
  draw();
  return image;
}

/** For the tests. */
export function faceState() {
  return { ...state };
}
