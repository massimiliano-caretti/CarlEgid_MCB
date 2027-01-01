/**
 * Slice viewer of the right panel (preview_kind "medimage": medical_image / inspect_file on DICOM, NIfTI, NRRD,
 * MetaImage, Analyze, engine/tools/formats/medical_imaging.py).
 *
 *  - a volume: plane (axial / coronal / sagittal) and a slider over its slices; a 2-D image or a cine: a slider over
 *    the frames, with Play for a cine
 *  - window: the presets of the modality (file, auto, full; CT: brain, lung, bone...) or center / width
 *  - every slice is drawn by the engine (GET /api/medimaging/volumes/{token}/slice.png, only for the owner of the
 *    chat) and fetched with the session's headers; requests are coalesced while the slider moves
 *  - the notice "not a medical device, not for diagnosis" stays under the image
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";

const PLANES = ["axial", "coronal", "sagittal"];

export class MedImageView {
  /** @param {{token: string, kind: string, counts: Object<string, number>, presets?: string[], title: string, png_id?: string}} preview */
  constructor(preview, client) {
    this.preview = preview;
    this.client = client;
    this.isVolume = preview.kind === "volume";
    this.plane = this.isVolume ? "axial" : "frame";
    this.index = {};
    Object.entries(preview.counts || {}).forEach(([plane, count]) => { this.index[plane] = Math.floor((count || 1) / 2); });
    this.preset = "";
    this.pending = false;
    this.queued = false;
    this.objectUrl = null;
    this.timer = null;
    this.image = el("img.medimage-image", { alt: preview.title || "" });
    this.status = el("span.medimage-status.muted", { text: t("Loading...") });
    this.slider = el("input.medimage-slider", { type: "range", min: "0", step: "1", oninput: () => this.onSlide() });
    this.position = el("span.medimage-position");
    this.center = el("input.medimage-number", { type: "number", placeholder: t("center"), onchange: () => this.onCustom() });
    this.width = el("input.medimage-number", { type: "number", min: "1", placeholder: t("width"), onchange: () => this.onCustom() });
    this.root = el("div.medimage-viewer", {}, [
      this.renderToolbar(),
      el("div.medimage-stage", {}, [this.image]),
      el("div.medimage-slider-row", {}, [this.slider, this.position]),
      el("div.medimage-notice", { text: t("CarlEgid is not a medical device and does not give diagnoses: for viewing only.") }),
    ]);
    this.syncSlider();
    this.draw();
  }

  renderToolbar() {
    const items = [];
    if (this.isVolume) {
      const plane = el("select.medimage-select", { title: t("Plane"), onchange: (event) => { this.plane = event.target.value; this.syncSlider(); this.draw(); } },
        PLANES.map((name) => el("option", { value: name, text: t(name) })));
      items.push(plane);
    } else if ((this.preview.counts || {}).frame > 1) {
      items.push(el("button.canvas-action", { onclick: () => this.togglePlay(), title: t("Play the frames") }, [t("Play")]));
    }
    const presets = el("select.medimage-select", { title: t("Window"), onchange: (event) => {
      this.preset = event.target.value; this.center.value = ""; this.width.value = ""; this.draw();
    } }, (this.preview.presets || ["file", "auto", "full"]).map((name) => el("option", { value: name, text: name.replace(/_/g, " ") })));
    items.push(el("span.muted", { text: t("Window") }), presets, this.center, this.width, this.status);
    return el("div.medimage-toolbar", {}, items);
  }

  count() {
    return (this.preview.counts || {})[this.plane] || 1;
  }

  syncSlider() {
    this.slider.max = String(this.count() - 1);
    this.slider.value = String(this.index[this.plane] || 0);
    this.position.textContent = `${(this.index[this.plane] || 0) + 1} / ${this.count()}`;
  }

  onSlide() {
    this.index[this.plane] = Number(this.slider.value);
    this.position.textContent = `${this.index[this.plane] + 1} / ${this.count()}`;
    this.draw();
  }

  onCustom() {
    if (this.center.value !== "" && Number(this.width.value) > 0) this.draw();
  }

  togglePlay() {
    if (this.timer) {
      clearInterval(this.timer);
      this.timer = null;
      return;
    }
    const delay = Math.max(40, Math.min(1000, Number(this.preview.frame_ms) || 100));
    this.timer = setInterval(() => {
      if (!this.root.isConnected) { clearInterval(this.timer); this.timer = null; return; }
      this.index.frame = ((this.index.frame || 0) + 1) % this.count();
      this.syncSlider();
      this.draw();
    }, delay);
  }

  url() {
    const params = new URLSearchParams({ plane: this.plane, index: String(this.index[this.plane] || 0) });
    if (this.center.value !== "" && Number(this.width.value) > 0) {
      params.set("center", this.center.value);
      params.set("width", this.width.value);
    } else if (this.preset) {
      params.set("preset", this.preset);
    }
    return `/api/medimaging/volumes/${encodeURIComponent(this.preview.token)}/slice.png?${params}`;
  }

  /** One request at a time; a slider moved meanwhile draws its last position afterwards. */
  async draw() {
    if (this.pending) { this.queued = true; return; }
    this.pending = true;
    try {
      const response = await this.client.request(this.url());
      const blob = await response.blob();
      if (this.objectUrl) URL.revokeObjectURL(this.objectUrl);
      this.objectUrl = URL.createObjectURL(blob);
      this.image.src = this.objectUrl;
      const center = response.headers.get("X-Window-Center");
      const width = response.headers.get("X-Window-Width");
      this.status.textContent = center ? t("center {center}, width {width}", { center, width }) : "";
    } catch (error) {
      this.status.textContent = t("The image cannot be shown: {error}", { error: error.message });
      if (this.preview.png_id && !this.image.src) {
        this.image.src = this.client.fileUrl({ url: `/api/files/${this.preview.png_id}` });
      }
    } finally {
      this.pending = false;
      if (this.queued) { this.queued = false; this.draw(); }
    }
  }
}
