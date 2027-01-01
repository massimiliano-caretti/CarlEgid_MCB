/**
 * Pure parts of the 3D viewer (no DOM, no WebGL: tested with node).
 *
 *  Parsers   parseSTL (binary + ASCII), parseGLB (glTF 2.0 binary: node transforms, materials, indexed or not,
 *            float / uint8 / uint16 / uint32 accessors, byteStride), parseOBJ (o / g groups, polygons fanned into
 *            triangles, negative indices). Each returns a model:
 *              { format, upAxis: "Z" | "Y", unitToMm, unitsKnown, parts: [{ name, positions, indices, color }] }
 *            positions = Float32Array (x y z ...), indices = Uint32Array or null, color = [r, g, b, a] or null.
 *  Scene     prepareScene(model): Z up, millimetres, one flat-shaded triangle soup per part (positions + normals,
 *            no indices: drawArrays), the bounding box and the triangle count; a molecule's GLB keeps lengthUnit "Å"
 *            (1 Å stored as 1 mm) and its atom count.
 *  Camera    an orbit camera around a target, Z up: orbit (yaw / pitch), zoom (distance), pan (in the view plane),
 *            fitCamera to a bounding box, and the column-major matrices WebGL wants (perspective, lookAt, multiply).
 *  Helpers   niceStep (grid spacing 1-2-5 x 10^k), gridLines, wireLines (triangle edges as line pairs), formatSize.
 */

export const DEFAULT_COLOR = [0.72, 0.74, 0.78, 1];

// --------------------------------------------------------------------------- parsers

/** True when the buffer is a binary STL (the size matches the triangle count of the header). */
export function isBinarySTL(buffer) {
  if (buffer.byteLength < 84) return false;
  const count = new DataView(buffer).getUint32(80, true);
  return 84 + count * 50 === buffer.byteLength;
}

export function parseSTL(buffer) {
  const model = { format: "STL", upAxis: "Z", unitToMm: 1, unitsKnown: false, parts: [] };
  if (isBinarySTL(buffer)) {
    const view = new DataView(buffer);
    const count = view.getUint32(80, true);
    const positions = new Float32Array(count * 9);
    for (let i = 0; i < count; i += 1) {
      const base = 84 + i * 50 + 12;                 // skip the stored normal: recomputed from the vertices
      for (let k = 0; k < 9; k += 1) positions[i * 9 + k] = view.getFloat32(base + k * 4, true);
    }
    model.parts.push({ name: "STL", positions, indices: null, color: null });
    return model;
  }
  const text = new TextDecoder().decode(buffer);
  if (!/^\s*solid/i.test(text) || !/facet/i.test(text)) throw new Error("not an STL file");
  const numbers = [];
  const pattern = /vertex\s+([-+.\deE]+)\s+([-+.\deE]+)\s+([-+.\deE]+)/g;
  let match;
  while ((match = pattern.exec(text))) numbers.push(Number(match[1]), Number(match[2]), Number(match[3]));
  const usable = numbers.length - (numbers.length % 9);
  model.parts.push({ name: (text.match(/^\s*solid[ \t]+([^\r\n]*)/i)?.[1] || "STL").trim() || "STL",
    positions: new Float32Array(numbers.slice(0, usable)), indices: null, color: null });
  return model;
}

const COMPONENTS = { SCALAR: 1, VEC2: 2, VEC3: 3, VEC4: 4, MAT4: 16 };
const READERS = {
  5120: ["getInt8", 1], 5121: ["getUint8", 1], 5122: ["getInt16", 2], 5123: ["getUint16", 2],
  5125: ["getUint32", 4], 5126: ["getFloat32", 4],
};

function readAccessor(json, binary, index) {
  const accessor = json.accessors[index];
  const view = json.bufferViews[accessor.bufferView];
  const [getter, size] = READERS[accessor.componentType] || [];
  if (!getter) throw new Error(`accessor type ${accessor.componentType} not supported`);
  const width = COMPONENTS[accessor.type] || 1;
  const stride = view.byteStride || size * width;
  const start = (view.byteOffset || 0) + (accessor.byteOffset || 0);
  const out = new Array(accessor.count * width);
  const data = new DataView(binary.buffer, binary.byteOffset, binary.byteLength);
  for (let i = 0; i < accessor.count; i += 1) {
    for (let k = 0; k < width; k += 1) out[i * width + k] = data[getter](start + i * stride + k * size, true);
  }
  return out;
}

/** 4x4 column-major matrix of a glTF node (matrix, or translation * rotation * scale). */
export function nodeMatrix(node) {
  if (Array.isArray(node.matrix) && node.matrix.length === 16) return Float32Array.from(node.matrix);
  const [tx, ty, tz] = node.translation || [0, 0, 0];
  const [x, y, z, w] = node.rotation || [0, 0, 0, 1];
  const [sx, sy, sz] = node.scale || [1, 1, 1];
  return new Float32Array([
    (1 - 2 * (y * y + z * z)) * sx, 2 * (x * y + z * w) * sx, 2 * (x * z - y * w) * sx, 0,
    2 * (x * y - z * w) * sy, (1 - 2 * (x * x + z * z)) * sy, 2 * (y * z + x * w) * sy, 0,
    2 * (x * z + y * w) * sz, 2 * (y * z - x * w) * sz, (1 - 2 * (x * x + y * y)) * sz, 0,
    tx, ty, tz, 1,
  ]);
}

function transformPoints(matrix, points) {
  const out = new Float32Array(points.length);
  for (let i = 0; i < points.length; i += 3) {
    const x = points[i]; const y = points[i + 1]; const z = points[i + 2];
    out[i] = matrix[0] * x + matrix[4] * y + matrix[8] * z + matrix[12];
    out[i + 1] = matrix[1] * x + matrix[5] * y + matrix[9] * z + matrix[13];
    out[i + 2] = matrix[2] * x + matrix[6] * y + matrix[10] * z + matrix[14];
  }
  return out;
}

export function parseGLB(buffer) {
  const view = new DataView(buffer);
  if (buffer.byteLength < 20 || view.getUint32(0, true) !== 0x46546c67) throw new Error("not a GLB file");
  if (view.getUint32(4, true) !== 2) throw new Error("only glTF 2.0 is supported");
  let json = null;
  let binary = new Uint8Array(0);
  for (let offset = 12; offset + 8 <= buffer.byteLength;) {
    const length = view.getUint32(offset, true);
    const type = view.getUint32(offset + 4, true);
    const chunk = new Uint8Array(buffer, offset + 8, Math.min(length, buffer.byteLength - offset - 8));
    if (type === 0x4e4f534a) json = JSON.parse(new TextDecoder().decode(chunk));
    else if (type === 0x004e4942) binary = chunk;
    offset += 8 + length;
  }
  if (!json) throw new Error("GLB without a JSON chunk");
  if ((json.extensionsRequired || []).some((name) => /draco|meshopt/i.test(name))) throw new Error("compressed meshes are not supported");
  const extras = json.asset?.extras || {};
  const model = { format: "GLB", upAxis: "Y", unitToMm: 1000, unitsKnown: extras.units_known !== false, parts: [] };
  // A molecule converted by the engine (engine/formats/mesh3d/molecule.py): 1 Å is stored as 1 mm, sizes read in Å
  if (extras.display_unit === "Å") Object.assign(model, { lengthUnit: "Å", atoms: Number(extras.atoms) || 0 });
  const materials = json.materials || [];
  const meshes = json.meshes || [];
  // The primitives of one node share a group: the viewer's part list shows (and hides) them as one part
  const addMesh = (meshIndex, matrix, name, group) => {
    const primitives = meshes[meshIndex]?.primitives || [];
    primitives.forEach((primitive, number) => {
      if ((primitive.mode ?? 4) !== 4 || primitive.attributes?.POSITION === undefined) return;
      const positions = transformPoints(matrix, readAccessor(json, binary, primitive.attributes.POSITION));
      const indices = primitive.indices !== undefined ? Uint32Array.from(readAccessor(json, binary, primitive.indices)) : null;
      const factor = materials[primitive.material]?.pbrMetallicRoughness?.baseColorFactor;
      model.parts.push({ name: primitives.length > 1 ? `${name} [${number}]` : name, positions, indices,
        color: Array.isArray(factor) ? factor.slice(0, 4) : null, group, label: name });
    });
  };
  const nodes = json.nodes || [];
  const scene = (json.scenes || [])[json.scene || 0];
  if (scene && nodes.length) {
    const visit = (index, parent, depth) => {
      const node = nodes[index];
      if (!node || depth > 64) return;
      const matrix = multiply(parent, nodeMatrix(node));
      if (node.mesh !== undefined) addMesh(node.mesh, matrix, node.name || meshes[node.mesh]?.name || `node ${index}`, `node ${index}`);
      (node.children || []).forEach((child) => visit(child, matrix, depth + 1));
    };
    (scene.nodes || []).forEach((root) => visit(root, identity(), 0));
  } else {
    meshes.forEach((mesh, index) => addMesh(index, identity(), mesh.name || `mesh ${index}`, `mesh ${index}`));
  }
  if (!model.parts.length) throw new Error("the GLB has no triangle meshes");
  return model;
}

export function parseOBJ(text) {
  const model = { format: "OBJ", upAxis: "Y", unitToMm: 1, unitsKnown: false, parts: [] };
  const vertices = [];
  let current = null;
  const start = (name) => { current = { name, positions: [], indices: null, color: null }; model.parts.push(current); };
  for (const raw of text.split(/\r?\n/)) {
    const line = raw.trim();
    if (line.startsWith("v ")) {
      const [, x, y, z] = line.split(/\s+/);
      vertices.push([Number(x), Number(y), Number(z)]);
    } else if (line.startsWith("o ") || line.startsWith("g ")) {
      start(line.slice(2).trim() || `part ${model.parts.length + 1}`);
    } else if (line.startsWith("f ")) {
      if (!current) start("OBJ");
      const corners = line.slice(2).trim().split(/\s+/).map((token) => {
        const index = parseInt(token.split("/")[0], 10);
        return index < 0 ? vertices.length + index : index - 1;
      }).filter((index) => index >= 0 && index < vertices.length);
      for (let k = 1; k + 1 < corners.length; k += 1) {
        for (const corner of [corners[0], corners[k], corners[k + 1]]) current.positions.push(...vertices[corner]);
      }
    }
  }
  model.parts = model.parts.filter((part) => part.positions.length).map((part) => ({ ...part, positions: Float32Array.from(part.positions) }));
  if (!model.parts.length) throw new Error("the OBJ file has no faces");
  return model;
}

/** The parser for a file name (by extension); null when the browser cannot read that format itself. */
export function parserFor(name) {
  const extension = String(name || "").split(".").pop().toLowerCase();
  return { stl: (data) => parseSTL(data), glb: (data) => parseGLB(data), obj: (data) => parseOBJ(new TextDecoder().decode(data)) }[extension] || null;
}

// --------------------------------------------------------------------------- scene

/**
 * Z up, millimetres, flat-shaded triangle soups: { parts: [{ name, color, positions, normals, triangles }], bounds,
 * triangles }. A Y-up file (glTF, OBJ) is turned (x, y, z) -> (x, -z, y), so its "up" stays up.
 */
export function prepareScene(model) {
  const scale = model.unitToMm || 1;
  const yUp = model.upAxis === "Y";
  const min = [Infinity, Infinity, Infinity];
  const max = [-Infinity, -Infinity, -Infinity];
  let total = 0;
  const parts = model.parts.map((part, index) => {
    const source = part.positions;
    const count = part.indices ? part.indices.length - (part.indices.length % 3) : source.length / 3 - ((source.length / 3) % 3);
    const positions = new Float32Array(count * 3);
    for (let i = 0; i < count; i += 1) {
      const v = part.indices ? part.indices[i] : i;
      const x = source[v * 3] * scale; const y = source[v * 3 + 1] * scale; const z = source[v * 3 + 2] * scale;
      positions[i * 3] = x;
      positions[i * 3 + 1] = yUp ? -z : y;
      positions[i * 3 + 2] = yUp ? y : z;
      for (let k = 0; k < 3; k += 1) {
        const value = positions[i * 3 + k];
        if (value < min[k]) min[k] = value;
        if (value > max[k]) max[k] = value;
      }
    }
    total += count / 3;
    const name = part.name || `part ${index + 1}`;
    return { name, group: part.group || name, label: part.label || name, color: part.color || DEFAULT_COLOR, positions,
      normals: flatNormals(positions), triangles: count / 3, visible: true };
  });
  const empty = !Number.isFinite(min[0]);
  return { parts, triangles: total, bounds: empty ? { min: [0, 0, 0], max: [0, 0, 0] } : { min, max },
    unitsKnown: Boolean(model.unitsKnown), format: model.format, lengthUnit: model.lengthUnit || "mm", atoms: model.atoms || 0 };
}

/** One normal per triangle, repeated on its three corners (flat shading); degenerate triangles get (0, 0, 1). */
export function flatNormals(positions) {
  const normals = new Float32Array(positions.length);
  for (let i = 0; i < positions.length; i += 9) {
    const ux = positions[i + 3] - positions[i]; const uy = positions[i + 4] - positions[i + 1]; const uz = positions[i + 5] - positions[i + 2];
    const vx = positions[i + 6] - positions[i]; const vy = positions[i + 7] - positions[i + 1]; const vz = positions[i + 8] - positions[i + 2];
    let nx = uy * vz - uz * vy; let ny = uz * vx - ux * vz; let nz = ux * vy - uy * vx;
    const length = Math.hypot(nx, ny, nz);
    if (length > 0) { nx /= length; ny /= length; nz /= length; } else { nx = 0; ny = 0; nz = 1; }
    for (let k = 0; k < 3; k += 1) normals.set([nx, ny, nz], i + k * 3);
  }
  return normals;
}

/** Bounding box size "120 × 86 × 93 mm" (one decimal under 100); a molecule's in Å. */
export function formatSize(bounds, unit = "mm") {
  const size = bounds.max.map((value, k) => value - bounds.min[k]);
  return `${size.map((value) => (Math.abs(value) >= 100 ? value.toFixed(0) : String(Number(value.toFixed(1))))).join(" × ")} ${unit}`;
}

// --------------------------------------------------------------------------- matrices (column-major)

export function identity() {
  return new Float32Array([1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]);
}

export function multiply(a, b) {
  const out = new Float32Array(16);
  for (let column = 0; column < 4; column += 1) {
    for (let row = 0; row < 4; row += 1) {
      let sum = 0;
      for (let k = 0; k < 4; k += 1) sum += a[k * 4 + row] * b[column * 4 + k];
      out[column * 4 + row] = sum;
    }
  }
  return out;
}

export function perspective(fovY, aspect, near, far) {
  const f = 1 / Math.tan(fovY / 2);
  const range = 1 / (near - far);
  return new Float32Array([f / aspect, 0, 0, 0, 0, f, 0, 0, 0, 0, (far + near) * range, -1, 0, 0, 2 * far * near * range, 0]);
}

const subtract = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
export function normalize(v) {
  const length = Math.hypot(v[0], v[1], v[2]) || 1;
  return [v[0] / length, v[1] / length, v[2] / length];
}

export function lookAt(eye, target, up) {
  const z = normalize(subtract(eye, target));
  const x = normalize(cross(up, z));
  const y = cross(z, x);
  return new Float32Array([x[0], y[0], z[0], 0, x[1], y[1], z[1], 0, x[2], y[2], z[2], 0,
    -dot(x, eye), -dot(y, eye), -dot(z, eye), 1]);
}

/** A point through a 4x4 matrix with the perspective divide: [x, y, z] in normalised device coordinates. */
export function project(matrix, point) {
  const [x, y, z] = point;
  const w = matrix[3] * x + matrix[7] * y + matrix[11] * z + matrix[15];
  return [0, 1, 2].map((r) => (matrix[r] * x + matrix[4 + r] * y + matrix[8 + r] * z + matrix[12 + r]) / w);
}

// --------------------------------------------------------------------------- orbit camera (Z up)

export const FOV_Y = (45 * Math.PI) / 180;
const PITCH_LIMIT = (89 * Math.PI) / 180;
const ORBIT_RADIANS_PER_PX = 0.008;

/** The camera that shows the whole box from the front-right, a little above (the 3/4 view of the PNG preview). */
export function fitCamera(bounds, aspect = 1) {
  const target = bounds.min.map((value, k) => (value + bounds.max[k]) / 2);
  const radius = Math.max(1e-6, Math.hypot(...bounds.max.map((value, k) => value - bounds.min[k])) / 2);
  const halfFov = Math.min(FOV_Y, 2 * Math.atan(Math.tan(FOV_Y / 2) * aspect)) / 2;
  const distance = (radius / Math.sin(halfFov)) * 1.08;
  return { target, distance, yaw: (-60 * Math.PI) / 180, pitch: (25 * Math.PI) / 180, radius,
    minDistance: radius * 0.05, maxDistance: radius * 40 };
}

export function eyePosition(camera) {
  const c = Math.cos(camera.pitch);
  return [camera.target[0] + camera.distance * c * Math.cos(camera.yaw),
    camera.target[1] + camera.distance * c * Math.sin(camera.yaw),
    camera.target[2] + camera.distance * Math.sin(camera.pitch)];
}

/** Dragging right turns the model to the right; dragging up looks at it from higher up (pitch kept below the poles). */
export function orbit(camera, dxPx, dyPx) {
  camera.yaw -= dxPx * ORBIT_RADIANS_PER_PX;
  camera.pitch = Math.max(-PITCH_LIMIT, Math.min(PITCH_LIMIT, camera.pitch + dyPx * ORBIT_RADIANS_PER_PX));
  return camera;
}

/** factor < 1 comes closer; the distance stays between minDistance and maxDistance. */
export function zoom(camera, factor) {
  camera.distance = Math.max(camera.minDistance, Math.min(camera.maxDistance, camera.distance * factor));
  return camera;
}

/** Moves the target in the view plane so the model follows the pointer (pixels of a viewport heightPx tall). */
export function pan(camera, dxPx, dyPx, heightPx) {
  const eye = eyePosition(camera);
  const forward = normalize(subtract(camera.target, eye));
  const right = normalize(cross(forward, [0, 0, 1]));
  const up = cross(right, forward);
  const perPixel = (2 * camera.distance * Math.tan(FOV_Y / 2)) / Math.max(1, heightPx);
  for (let k = 0; k < 3; k += 1) camera.target[k] += (-dxPx * right[k] + dyPx * up[k]) * perPixel;
  return camera;
}

/** View-projection matrix and the clip planes, from the camera and the aspect ratio. */
export function viewProjection(camera, aspect) {
  const eye = eyePosition(camera);
  const near = Math.max(camera.distance - camera.radius * 4, camera.distance * 0.01, 1e-4);
  const far = camera.distance + camera.radius * 8;
  return { matrix: multiply(perspective(FOV_Y, aspect, near, far), lookAt(eye, camera.target, [0, 0, 1])), eye };
}

// --------------------------------------------------------------------------- grid and wireframe

/** Grid spacing: 1, 2 or 5 x 10^k so that about `lines` lines cover `size`. */
export function niceStep(size, lines = 10) {
  const raw = Math.max(size, 1e-6) / lines;
  const power = 10 ** Math.floor(Math.log10(raw));
  const fraction = raw / power;
  return (fraction <= 1 ? 1 : fraction <= 2 ? 2 : fraction <= 5 ? 5 : 10) * power;
}

/** Floor grid under the model (z = bottom of the box), a margin around it: line pairs as a Float32Array. */
export function gridLines(bounds) {
  const sizeX = bounds.max[0] - bounds.min[0];
  const sizeY = bounds.max[1] - bounds.min[1];
  const step = niceStep(Math.max(sizeX, sizeY, 1e-3));
  const margin = step * 2;
  const x0 = Math.floor((bounds.min[0] - margin) / step) * step; const x1 = Math.ceil((bounds.max[0] + margin) / step) * step;
  const y0 = Math.floor((bounds.min[1] - margin) / step) * step; const y1 = Math.ceil((bounds.max[1] + margin) / step) * step;
  const z = bounds.min[2];
  const out = [];
  for (let x = x0; x <= x1 + step / 2; x += step) out.push(x, y0, z, x, y1, z);
  for (let y = y0; y <= y1 + step / 2; y += step) out.push(x0, y, z, x1, y, z);
  return { positions: new Float32Array(out), step };
}

/** The three edges of every triangle as line pairs (6 points per triangle). */
export function wireLines(positions) {
  const out = new Float32Array((positions.length / 9) * 18);
  for (let t = 0, o = 0; t < positions.length; t += 9) {
    for (const [a, b] of [[0, 1], [1, 2], [2, 0]]) {
      out.set(positions.subarray(t + a * 3, t + a * 3 + 3), o);
      out.set(positions.subarray(t + b * 3, t + b * 3 + 3), o + 3);
      o += 6;
    }
  }
  return out;
}
