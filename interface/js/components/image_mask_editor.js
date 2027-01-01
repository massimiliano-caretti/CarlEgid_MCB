/**
 * Brush editor for images: the user paints the area to change on an image of the
 * chat and writes what should appear there. The painted mask and the instruction go
 * to the engine (POST /api/images/edit), which adds the edited image to the conversation.
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { imageSource } from "../utils/photo_files.js";
import { openDialog } from "./dialog.js";
import { showToast } from "./toast.js";

const MASK_COLOR = "rgba(16, 163, 127, 0.55)";
const DEFAULT_BRUSH = 40;

/**
 * @param {object} file         image file of the chat ({ id, name, url })
 * @param {EngineClient} client
 * @param {Function} onEdited   called when the edited image has been added to the chat
 */
export function openMaskEditor(file, client, onEdited) {
  // However the dialog is closed (Cancel, Apply, X, Esc, backdrop) the resize listener goes with it
  const { close, body, footer } = openDialog({ title: t("Edit an area of the image"), wide: true,
    onClose: () => window.removeEventListener("resize", fit) });
  const image = el("img.mask-editor-image", { src: imageSource(file, client), alt: file.name, crossorigin: "anonymous" });
  const canvas = el("canvas.mask-editor-canvas");
  const stage = el("div.mask-editor-stage", {}, [image, canvas]);
  const brush = el("input", { type: "range", min: "8", max: "160", value: String(DEFAULT_BRUSH), title: t("Brush size") });
  const strength = el("input", { type: "range", min: "30", max: "95", value: "80", title: t("How much to change") });
  const instruction = el("input", { placeholder: t("What should appear in the painted area? e.g. \"a red hot-air balloon\"") });
  const apply = el("button.button.primary", { text: t("Apply") });
  const strokes = [];           // every stroke: { size, points: [[x, y], ...] } in image coordinates (0..1)
  let current = null;

  const redraw = () => {
    const context = canvas.getContext("2d");
    context.clearRect(0, 0, canvas.width, canvas.height);
    context.strokeStyle = MASK_COLOR;
    context.fillStyle = MASK_COLOR;
    context.lineCap = "round";
    context.lineJoin = "round";
    for (const stroke of strokes) drawStroke(context, stroke, canvas.width, canvas.height);
  };
  const fit = () => {
    canvas.width = image.clientWidth;
    canvas.height = image.clientHeight;
    redraw();
  };
  image.addEventListener("load", fit);
  window.addEventListener("resize", fit);

  const position = (event) => {
    const rect = canvas.getBoundingClientRect();
    return [(event.clientX - rect.left) / rect.width, (event.clientY - rect.top) / rect.height];
  };
  canvas.addEventListener("pointerdown", (event) => {
    canvas.setPointerCapture(event.pointerId);
    current = { size: Number(brush.value) / canvas.width, points: [position(event)] };
    strokes.push(current);
    redraw();
  });
  canvas.addEventListener("pointermove", (event) => {
    if (!current) return;
    current.points.push(position(event));
    redraw();
  });
  const endStroke = () => { current = null; };
  canvas.addEventListener("pointerup", endStroke);
  canvas.addEventListener("pointercancel", endStroke);

  body.append(
    el("p.muted", { text: t("Paint over the part of the image to change, then describe what should be there. The rest of the image stays as it is.") }),
    stage,
    el("div.form-row", {}, [
      el("label.form-field", {}, [t("Brush size"), brush]),
      el("label.form-field", {}, [t("How much to change"), strength]),
      el("button.button.small", { text: t("Undo stroke"), onclick: () => { strokes.pop(); redraw(); } }),
      el("button.button.small", { text: t("Clear"), onclick: () => { strokes.length = 0; redraw(); } }),
    ]),
    el("label.form-field", {}, [t("Instruction"), instruction]),
  );

  apply.addEventListener("click", async () => {
    if (!strokes.length) { showToast(t("Paint the area to change first"), { error: true }); return; }
    if (!instruction.value.trim()) { showToast(t("Describe what should appear in the painted area"), { error: true }); return; }
    apply.disabled = true;
    apply.textContent = t("Editing the image... (it can take a few minutes)");
    try {
      const mask = await buildMask(strokes, image.naturalWidth, image.naturalHeight);
      await client.editImageArea(file.id, instruction.value.trim(), mask, Number(strength.value) / 100);
      close();
      showToast(t("Edited image added to the chat"));
      onEdited();
    } catch (error) {
      showToast(error.message, { error: true });
      apply.disabled = false;
      apply.textContent = t("Apply");
    }
  });
  footer.append(el("button.button", { text: t("Cancel"), onclick: () => close() }), apply);
  instruction.focus();
}

function drawStroke(context, stroke, width, height) {
  context.lineWidth = stroke.size * width;
  context.beginPath();
  stroke.points.forEach(([x, y], index) => (index ? context.lineTo(x * width, y * height) : context.moveTo(x * width, y * height)));
  if (stroke.points.length === 1) {                 // a single click: a dot
    const [x, y] = stroke.points[0];
    context.arc(x * width, y * height, context.lineWidth / 2, 0, Math.PI * 2);
    context.fill();
  } else {
    context.stroke();
  }
}

/** PNG mask at the size of the original image: white strokes (area to change) on black. */
function buildMask(strokes, width, height) {
  const scale = Math.min(1, 1536 / Math.max(width, height));       // large images: a smaller mask is enough
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(width * scale);
  canvas.height = Math.round(height * scale);
  const context = canvas.getContext("2d");
  context.fillStyle = "#000";
  context.fillRect(0, 0, canvas.width, canvas.height);
  context.strokeStyle = "#fff";
  context.fillStyle = "#fff";
  context.lineCap = "round";
  context.lineJoin = "round";
  for (const stroke of strokes) drawStroke(context, stroke, canvas.width, canvas.height);
  return new Promise((resolve) => canvas.toBlob(resolve, "image/png"));
}
