/**
 * Interactive 3D viewer of the right panel, in plain WebGL (no library).
 *
 * Opens a mesh file of the chat by id (preview_kind "model3d": the card of create_3d_model / inspect_file, or the
 * "Open in 3D viewer" button of a 3D attachment; a molecule file too, as balls and sticks with sizes in Å). GLB and
 * STL are parsed in the browser (utils/mesh3d.js); every other mesh format (OBJ + MTL colours, 3MF, PLY, OFF,
 * glTF), a Sweet Home 3D home (.sh3d: walls with their door and window holes, room floors, the furniture's own
 * models) and a molecule (.xyz, .pdb, .mol, .sdf, .mol2) come converted to GLB by GET /api/files/{id}/model.glb
 * (per user), an OBJ falling back to the browser parser when the conversion fails.
 *
 *  - left drag orbits, right drag (or shift + left drag) pans, the wheel zooms; touch: one finger orbits, two fingers
 *    pinch to zoom and move together to pan; double click resets the view
 *  - Reset view, Wireframe (triangle edges over the faces), the part list with a visibility switch per part,
 *    the bounding box in millimetres, a floor grid under the model
 *  - two-sided lighting (a face seen from behind is lit like its front: open meshes still read), colours from the file
 *  - light and dark theme: the canvas is transparent over the panel background, grid and edges take the text colour
 *  - follows the panel size (ResizeObserver); draws only when something changed
 *  - no WebGL: the PNG preview of the model when there is one, otherwise a message; dispose() frees the GL context
 */

import { mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import {
  fitCamera, formatSize, gridLines, orbit, pan, parseOBJ, parserFor, prepareScene, viewProjection, wireLines, zoom,
} from "../utils/mesh3d.js";

const CONVERTED_IN_BROWSER = new Set(["glb", "stl"]);
const MAX_WIREFRAME_TRIANGLES = 2_000_000;
const WHEEL_ZOOM = 1.0015;

const VERTEX_SHADER = `
attribute vec3 a_position;
attribute vec3 a_normal;
uniform mat4 u_matrix;
varying vec3 v_normal;
void main() {
  v_normal = a_normal;
  gl_Position = u_matrix * vec4(a_position, 1.0);
}`;

const FRAGMENT_SHADER = `
precision mediump float;
uniform vec4 u_color;
uniform vec3 u_key;
uniform vec3 u_fill;
uniform float u_lit;
varying vec3 v_normal;
void main() {
  vec3 n = normalize(v_normal);
  if (!gl_FrontFacing) n = -n;
  float light = 0.32 + 0.58 * max(dot(n, u_key), 0.0) + 0.22 * max(dot(n, u_fill), 0.0);
  gl_FragColor = vec4(u_color.rgb * mix(1.0, light, u_lit), u_color.a);
}`;

/**
 * How a generated mesh was made (OBJ-5; engine/formats/mesh3d/route_notice.py, the same three routes named apart):
 * shown on the 3D card and above the viewer. None of them is a measurement; every file carries the AI-generated mark.
 */
const ROUTE_NOTICES = {
  library: mark("Procedural builder: generated from named parts and sizes, not a measurement of a real object. AI-generated."),
  code: mark("Generated code: shapes written as code by the AI model, a guess, not a measurement of a real object. AI-generated."),
  photo: mark("Photographic reconstruction: invented geometry, not a measurement; the unseen sides are guesses. AI-generated."),
};

/** The notice of a card or preview with a route (library | code | photo), null without one (a file the user gave). */
export function routeNotice(file) {
  const text = ROUTE_NOTICES[file?.route];
  return text ? el(`small.model3d-route.model3d-route-${file.route}`, { text: t(text), role: "note" }) : null;
}

/** The preview that opens a chat file in the viewer (used by the attachment button and the cards). */
export function model3dPreview(file) {
  return { id: `model3d-${file.file_id}`, kind: "preview", preview_kind: "model3d", title: file.name || file.file_name,
    file_id: file.file_id, file_name: file.file_name || file.name, preview_id: file.preview_id || null,
    ...(ROUTE_NOTICES[file.route] ? { route: file.route } : {}) };
}

/** File names the viewer opens (by extension): meshes, a Sweet Home 3D home, molecules (balls and sticks). */
export function isMeshFileName(name) {
  return /\.(stl|obj|glb|gltf|3mf|ply|off|sh3d|xyz|pdb|ent|mol|sdf|sd|mol2)$/i.test(String(name || ""));
}

export class Model3DViewer {
  /** @param {{file_id: string, file_name: string, title: string, preview_id?: string}} preview */
  constructor(preview, client) {
    this.preview = preview;
    this.client = client;
    this.wireframe = false;
    this.disposed = false;
    this.frame = 0;
    this.pointers = new Map();
    this.status = el("span.model3d-status.muted", { text: t("Loading the 3D model...") });
    this.stage = el("div.model3d-stage");
    this.partList = el("div.model3d-parts");
    this.root = el("div.model3d-viewer", {}, [this.renderToolbar(), routeNotice(preview), this.stage, this.partList]);
    this.load();
  }

  renderToolbar() {
    this.wireButton = el("button.canvas-action", { "aria-pressed": "false", onclick: () => this.toggleWireframe() }, [t("Wireframe")]);
    const download = this.preview.file_id
      ? el("a.canvas-action", { href: this.client.fileUrl({ url: `/api/files/${this.preview.file_id}` }, true), download: this.preview.file_name || "" }, [t("Download")])
      : null;
    return el("div.model3d-toolbar", {}, [
      el("button.canvas-action", { onclick: () => this.resetView(), title: t("Back to the starting view (or double click)") }, [t("Reset view")]),
      this.wireButton, download, this.status,
    ]);
  }

  // ------------------------------------------------------------ loading
  async load() {
    const name = this.preview.file_name || "";
    const extension = name.split(".").pop().toLowerCase();
    try {
      let model;
      if (CONVERTED_IN_BROWSER.has(extension)) {
        model = parserFor(name)(await this.fetchBytes(`/api/files/${this.preview.file_id}`));
      } else {
        try {
          model = parserFor("x.glb")(await this.fetchBytes(`/api/files/${this.preview.file_id}/model.glb`));
        } catch (error) {
          if (extension !== "obj") throw error;
          model = parseOBJ(new TextDecoder().decode(await this.fetchBytes(`/api/files/${this.preview.file_id}`)));
        }
      }
      if (this.disposed) return;
      this.scene = prepareScene(model);
      this.start();
    } catch (error) {
      if (!this.disposed) this.fail(t("The 3D model cannot be shown: {error}", { error: error.message }));
    }
  }

  async fetchBytes(path) {
    const response = await this.client.request(path);
    return response.arrayBuffer();
  }

  fail(text) {
    this.status.textContent = "";
    const image = this.preview.preview_id
      ? el("img.model3d-fallback", { src: this.client.fileUrl({ url: `/api/files/${this.preview.preview_id}` }), alt: this.preview.title || "" })
      : null;
    this.stage.replaceChildren(el("p.muted.preview-note", { text }), image);
  }

  // ------------------------------------------------------------ WebGL set-up
  start() {
    const canvas = el("canvas.model3d-canvas", { tabindex: "0", "aria-label": t("3D model: drag to rotate, wheel to zoom") });
    const gl = canvas.getContext && (canvas.getContext("webgl", { antialias: true, alpha: true, premultipliedAlpha: false })
      || canvas.getContext("experimental-webgl"));
    if (!gl) {
      this.fail(t("This browser cannot show 3D (WebGL is off): here is the still preview."));
      return;
    }
    this.canvas = canvas;
    this.gl = gl;
    this.stage.replaceChildren(canvas);
    this.program = buildProgram(gl);
    this.locations = {
      position: gl.getAttribLocation(this.program, "a_position"), normal: gl.getAttribLocation(this.program, "a_normal"),
      matrix: gl.getUniformLocation(this.program, "u_matrix"), color: gl.getUniformLocation(this.program, "u_color"),
      key: gl.getUniformLocation(this.program, "u_key"), fill: gl.getUniformLocation(this.program, "u_fill"),
      lit: gl.getUniformLocation(this.program, "u_lit"),
    };
    this.scene.parts.forEach((part) => {
      part.positionBuffer = upload(gl, part.positions);
      part.normalBuffer = upload(gl, part.normals);
    });
    const grid = gridLines(this.scene.bounds);
    this.grid = { buffer: upload(gl, grid.positions), count: grid.positions.length / 3 };
    this.renderInfo(grid.step);
    this.renderParts();
    this.bindInput(canvas);
    this.resetView();
    if (typeof ResizeObserver === "function") {
      // Until the user moves the camera, a new panel size frames the model again
      this.resizeObserver = new ResizeObserver(() => { if (!this.touched) this.resetView(); else this.requestDraw(); });
      this.resizeObserver.observe(this.stage);
    }
  }

  renderInfo(step) {
    const grid = Number(step.toPrecision(3));
    if (this.scene.lengthUnit === "Å") {
      // A molecule: balls and sticks, sizes and grid in ångström (1 Å is stored as 1 mm)
      this.status.textContent = `${formatSize(this.scene.bounds, "Å")} · ${t("{n} atoms", { n: this.scene.atoms.toLocaleString() })}`
        + ` · ${t("grid {step} Å", { step: grid })}`;
      return;
    }
    const units = this.scene.unitsKnown ? "" : ` ${t("(units not stated by the file: read as mm)")}`;
    this.status.textContent = `${formatSize(this.scene.bounds)}${units} · ${t("{n} triangles", { n: this.scene.triangles.toLocaleString() })}`
      + ` · ${t("grid {step} mm", { step: grid })}`;
  }

  renderParts() {
    // One entry per group (a GLB node: a piece of furniture with several materials is one part)
    const groups = new Map();
    this.scene.parts.forEach((part) => {
      const key = part.group || part.name;
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(part);
    });
    if (groups.size < 2) { this.partList.replaceChildren(); return; }
    this.partList.replaceChildren(el("div.model3d-parts-title", { text: t("Parts") }), ...[...groups.values()].map((members) => {
      const box = el("input", { type: "checkbox", checked: true });
      box.addEventListener("change", () => { members.forEach((part) => { part.visible = box.checked; }); this.requestDraw(); });
      const main = members.reduce((best, part) => (part.triangles > best.triangles ? part : best), members[0]);
      const [r, g, b] = main.color.map((value) => Math.round(Math.max(0, Math.min(1, value)) * 255));
      return el("label.model3d-part", {}, [box, el("span.model3d-swatch", { style: `background:rgb(${r},${g},${b})` }), el("span", { text: main.label || main.name })]);
    }));
  }

  // ------------------------------------------------------------ interaction
  bindInput(canvas) {
    canvas.addEventListener("contextmenu", (event) => event.preventDefault());
    canvas.addEventListener("dblclick", () => this.resetView());
    canvas.addEventListener("wheel", (event) => {
      event.preventDefault();
      if (!this.camera) return;
      this.touched = true;
      zoom(this.camera, WHEEL_ZOOM ** (event.deltaMode === 1 ? event.deltaY * 30 : event.deltaY));
      this.requestDraw();
    }, { passive: false });
    canvas.addEventListener("pointerdown", (event) => {
      canvas.setPointerCapture?.(event.pointerId);
      this.pointers.set(event.pointerId, { x: event.clientX, y: event.clientY, button: event.button, shift: event.shiftKey });
    });
    const release = (event) => this.pointers.delete(event.pointerId);
    canvas.addEventListener("pointerup", release);
    canvas.addEventListener("pointercancel", release);
    canvas.addEventListener("pointermove", (event) => this.onPointerMove(event));
  }

  onPointerMove(event) {
    const previous = this.pointers.get(event.pointerId);
    if (!previous || !this.camera) return;
    this.touched = true;
    if (this.pointers.size >= 2) {
      // Two fingers: the change of their distance zooms, the movement of their midpoint pans
      const [a, b] = [...this.pointers.values()];
      const before = { distance: Math.hypot(a.x - b.x, a.y - b.y), x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
      previous.x = event.clientX;
      previous.y = event.clientY;
      const after = { distance: Math.hypot(a.x - b.x, a.y - b.y), x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
      if (before.distance > 0 && after.distance > 0) zoom(this.camera, before.distance / after.distance);
      pan(this.camera, after.x - before.x, after.y - before.y, this.canvas.clientHeight);
    } else {
      const dx = event.clientX - previous.x;
      const dy = event.clientY - previous.y;
      previous.x = event.clientX;
      previous.y = event.clientY;
      if (previous.button === 2 || previous.button === 1 || previous.shift || event.shiftKey) pan(this.camera, dx, dy, this.canvas.clientHeight);
      else orbit(this.camera, dx, dy);
    }
    this.requestDraw();
  }

  resetView() {
    if (!this.scene || !this.canvas) return;
    this.camera = fitCamera(this.scene.bounds, this.aspect());
    this.requestDraw();
  }

  toggleWireframe() {
    if (!this.gl) return;
    if (!this.wireframe && this.scene.triangles > MAX_WIREFRAME_TRIANGLES) {
      this.status.textContent = t("Too many triangles for the wireframe view");
      return;
    }
    this.wireframe = !this.wireframe;
    this.wireButton.setAttribute("aria-pressed", String(this.wireframe));
    this.wireButton.classList.toggle("active", this.wireframe);
    if (this.wireframe) {
      this.scene.parts.forEach((part) => {
        if (!part.wireBuffer) {
          const lines = wireLines(part.positions);
          part.wireBuffer = upload(this.gl, lines);
          part.wireCount = lines.length / 3;
        }
      });
    }
    this.requestDraw();
  }

  // ------------------------------------------------------------ drawing
  aspect() {
    const width = this.canvas?.clientWidth || 1;
    const height = this.canvas?.clientHeight || 1;
    return width / height;
  }

  requestDraw() {
    if (this.frame || this.disposed || !this.gl) return;
    this.frame = requestAnimationFrame(() => { this.frame = 0; this.draw(); });
  }

  draw() {
    const { gl, canvas, locations } = this;
    if (!gl || gl.isContextLost?.()) return;
    const ratio = window.devicePixelRatio || 1;
    const width = Math.max(1, Math.round(canvas.clientWidth * ratio));
    const height = Math.max(1, Math.round(canvas.clientHeight * ratio));
    if (canvas.width !== width || canvas.height !== height) { canvas.width = width; canvas.height = height; }
    gl.viewport(0, 0, width, height);
    gl.clearColor(0, 0, 0, 0);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    gl.enable(gl.DEPTH_TEST);
    gl.enable(gl.BLEND);
    // Colour blended by its alpha; the canvas alpha accumulated normally (the page shows through the empty parts)
    gl.blendFuncSeparate(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA, gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    gl.useProgram(this.program);
    const { matrix, eye } = viewProjection(this.camera, width / height);
    gl.uniformMatrix4fv(locations.matrix, false, matrix);
    // Key light from the viewer, a little above and to the left; a weaker fill from the other side
    const toEye = normalized(eye.map((value, k) => value - this.camera.target[k]));
    gl.uniform3fv(locations.key, normalized([toEye[0] - toEye[1] * 0.4, toEye[1] + toEye[0] * 0.4, toEye[2] + 0.6]));
    gl.uniform3fv(locations.fill, normalized([-toEye[0], -toEye[1], 0.3]));
    const ink = themeInk(this.root);

    gl.uniform1f(locations.lit, 0);
    gl.uniform4fv(locations.color, [...ink, 0.22]);
    drawBuffer(gl, locations, this.grid.buffer, null, gl.LINES, this.grid.count);

    gl.uniform1f(locations.lit, 1);
    if (this.wireframe) { gl.enable(gl.POLYGON_OFFSET_FILL); gl.polygonOffset(1, 1); }
    // Opaque parts first; see-through ones (window glass) after them without writing depth, so nothing behind
    // a pane disappears
    for (const seeThrough of [false, true]) {
      gl.depthMask(!seeThrough);
      for (const part of this.scene.parts) {
        if (!part.visible || !part.triangles || ((part.color[3] ?? 1) < 0.999) !== seeThrough) continue;
        gl.uniform4fv(locations.color, [part.color[0], part.color[1], part.color[2], part.color[3] ?? 1]);
        drawBuffer(gl, locations, part.positionBuffer, part.normalBuffer, gl.TRIANGLES, part.triangles * 3);
      }
    }
    gl.depthMask(true);
    gl.disable(gl.POLYGON_OFFSET_FILL);
    if (this.wireframe) {
      gl.uniform1f(locations.lit, 0);
      gl.uniform4fv(locations.color, [...ink, 0.55]);
      for (const part of this.scene.parts) {
        if (part.visible && part.wireBuffer) drawBuffer(gl, locations, part.wireBuffer, null, gl.LINES, part.wireCount);
      }
    }
  }

  /** Frees the GL context (browsers allow only a few at a time) and stops observing the panel. */
  dispose() {
    this.disposed = true;
    this.resizeObserver?.disconnect();
    if (this.frame) cancelAnimationFrame(this.frame);
    this.gl?.getExtension("WEBGL_lose_context")?.loseContext();
    this.gl = null;
  }
}

// --------------------------------------------------------------------------- GL helpers

function compile(gl, type, source) {
  const shader = gl.createShader(type);
  gl.shaderSource(shader, source);
  gl.compileShader(shader);
  if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(shader) || "shader error");
  return shader;
}

function buildProgram(gl) {
  const program = gl.createProgram();
  gl.attachShader(program, compile(gl, gl.VERTEX_SHADER, VERTEX_SHADER));
  gl.attachShader(program, compile(gl, gl.FRAGMENT_SHADER, FRAGMENT_SHADER));
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(program) || "program error");
  return program;
}

function upload(gl, data) {
  const buffer = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
  gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
  return buffer;
}

function drawBuffer(gl, locations, positions, normals, mode, count) {
  gl.bindBuffer(gl.ARRAY_BUFFER, positions);
  gl.enableVertexAttribArray(locations.position);
  gl.vertexAttribPointer(locations.position, 3, gl.FLOAT, false, 0, 0);
  if (normals && locations.normal >= 0) {
    gl.bindBuffer(gl.ARRAY_BUFFER, normals);
    gl.enableVertexAttribArray(locations.normal);
    gl.vertexAttribPointer(locations.normal, 3, gl.FLOAT, false, 0, 0);
  } else if (locations.normal >= 0) {
    gl.disableVertexAttribArray(locations.normal);
    gl.vertexAttrib3f(locations.normal, 0, 0, 1);
  }
  gl.drawArrays(mode, 0, count);
}

function normalized(v) {
  const length = Math.hypot(v[0], v[1], v[2]) || 1;
  return [v[0] / length, v[1] / length, v[2] / length];
}

/** The text colour of the theme as [r, g, b] in 0..1 (grid and edges follow light / dark mode). */
function themeInk(node) {
  const value = (typeof getComputedStyle === "function" && getComputedStyle(node).color) || "";
  const match = value.match(/(\d+(?:\.\d+)?)\D+(\d+(?:\.\d+)?)\D+(\d+(?:\.\d+)?)/);
  return match ? [Number(match[1]) / 255, Number(match[2]) / 255, Number(match[3]) / 255] : [0.5, 0.5, 0.5];
}
