// @ts-check
/**
 * Memory panel > Map (P33): the drawing of the map, an SVG force layout written here (no library). The nodes start on
 * a circle, one sector per kind (people, places, events, concepts), at a place fixed by their id (the same map is
 * drawn the same way every time); then a bounded number of steps of repulsion between all nodes, springs along the
 * edges and a pull to the centre, a few steps per animation frame so the page never stalls. Wheel zooms, a drag of
 * the background pans, a click (or Enter) on a node selects it.
 */

import { el } from "../utils/dom.js";
import { motionReduced } from "../utils/motion.js";

const SVG = "http://www.w3.org/2000/svg";
const KIND_ORDER = ["person", "place", "event", "concept"];
const WIDTH = 900;
const HEIGHT = 560;
const STEPS = 260;                 // layout steps in all (150 nodes: about 6 M pair visits, spread over frames)
const STEPS_PER_FRAME = 20;
const REPULSION = 2600;
const SPRING = 0.02;
const SPRING_LENGTH = 70;
const GRAVITY = 0.012;
const DAMPING = 0.82;
const LABELS_SHOWN = 45;           // labels always drawn: the nodes with the most memories (the others on hover)

/** A number in [0, 1) from a text: the same id always lands at the same starting place. */
function hashUnit(text) {
  let hash = 2166136261;
  for (let index = 0; index < text.length; index += 1) hash = Math.imul(hash ^ text.charCodeAt(index), 16777619);
  return (hash >>> 0) / 4294967296;
}

function svg(tag, attributes = {}) {
  const node = document.createElementNS(SVG, tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, String(value));
  return node;
}

/** @param {import("../types/api").MapNode[]} nodes */
function startPositions(nodes) {
  const sector = (2 * Math.PI) / KIND_ORDER.length;
  return nodes.map((node) => {
    const kind = Math.max(0, KIND_ORDER.indexOf(node.kind));
    const angle = sector * (kind + 0.1 + 0.8 * hashUnit(node.id));
    const radius = 80 + 170 * hashUnit(`${node.id}#r`);
    return { x: WIDTH / 2 + radius * Math.cos(angle), y: HEIGHT / 2 + radius * Math.sin(angle), vx: 0, vy: 0 };
  });
}

/** One step of the forces (all pairs repel, edges pull, the centre holds). */
function step(points, links) {
  for (let i = 0; i < points.length; i += 1) {
    const a = points[i];
    for (let j = i + 1; j < points.length; j += 1) {
      const b = points[j];
      const dx = a.x - b.x;
      const dy = a.y - b.y;
      const distance2 = Math.max(dx * dx + dy * dy, 25);
      const force = REPULSION / distance2;
      const distance = Math.sqrt(distance2);
      a.vx += (dx / distance) * force; a.vy += (dy / distance) * force;
      b.vx -= (dx / distance) * force; b.vy -= (dy / distance) * force;
    }
  }
  for (const [i, j, weight] of links) {
    const a = points[i];
    const b = points[j];
    const dx = b.x - a.x;
    const dy = b.y - a.y;
    const distance = Math.max(Math.sqrt(dx * dx + dy * dy), 1);
    const force = SPRING * Math.min(weight, 4) * (distance - SPRING_LENGTH);
    a.vx += (dx / distance) * force; a.vy += (dy / distance) * force;
    b.vx -= (dx / distance) * force; b.vy -= (dy / distance) * force;
  }
  for (const point of points) {
    point.vx = (point.vx + (WIDTH / 2 - point.x) * GRAVITY) * DAMPING;
    point.vy = (point.vy + (HEIGHT / 2 - point.y) * GRAVITY) * DAMPING;
    point.x = Math.min(WIDTH - 10, Math.max(10, point.x + point.vx));
    point.y = Math.min(HEIGHT - 10, Math.max(10, point.y + point.vy));
  }
}

/** Wheel zoom and background drag on the viewBox. */
function enablePanZoom(root) {
  const box = { x: 0, y: 0, w: WIDTH, h: HEIGHT };
  const apply = () => root.setAttribute("viewBox", `${box.x} ${box.y} ${box.w} ${box.h}`);
  root.addEventListener("wheel", (event) => {
    event.preventDefault();
    const factor = event.deltaY > 0 ? 1.15 : 1 / 1.15;
    const rect = root.getBoundingClientRect();
    const px = box.x + ((event.clientX - rect.left) / rect.width) * box.w;
    const py = box.y + ((event.clientY - rect.top) / rect.height) * box.h;
    box.w = Math.min(WIDTH * 3, Math.max(WIDTH / 6, box.w * factor));
    box.h = box.w * (HEIGHT / WIDTH);
    box.x = px - ((event.clientX - rect.left) / rect.width) * box.w;
    box.y = py - ((event.clientY - rect.top) / rect.height) * box.h;
    apply();
  }, { passive: false });
  let drag = null;
  root.addEventListener("pointerdown", (event) => {
    if (event.target !== root) return;
    drag = { x: event.clientX, y: event.clientY, bx: box.x, by: box.y };
    root.setPointerCapture(event.pointerId);
  });
  root.addEventListener("pointermove", (event) => {
    if (!drag) return;
    const rect = root.getBoundingClientRect();
    box.x = drag.bx - ((event.clientX - drag.x) / rect.width) * box.w;
    box.y = drag.by - ((event.clientY - drag.y) / rect.height) * box.h;
    apply();
  });
  root.addEventListener("pointerup", () => { drag = null; });
  apply();
}

/**
 * Draws the map into `host`; `onSelect(node)` on a click. Returns { select(id), stop() }.
 * @param {HTMLElement} host
 * @param {import("../types/api").MemoryMap} map
 * @param {(node: import("../types/api").MapNode) => void} onSelect
 * @param {(node: import("../types/api").MapNode) => string} labelOf  the name drawn next to a node
 * @param {(node: import("../types/api").MapNode) => string} describe  its tooltip
 */
export function drawMap(host, map, onSelect, labelOf, describe) {
  const nodes = map.nodes;
  const position = new Map(nodes.map((node, index) => [node.id, index]));
  const links = map.edges.filter((edge) => position.has(edge.source) && position.has(edge.target))
    .map((edge) => [position.get(edge.source), position.get(edge.target), edge.weight]);
  const points = startPositions(nodes);
  const root = svg("svg", { class: "memory-map-svg", role: "img", preserveAspectRatio: "xMidYMid meet" });
  const edgeLayer = svg("g", { class: "memory-map-edges" });
  const nodeLayer = svg("g");
  root.append(edgeLayer, nodeLayer);
  const lines = links.map(([, , weight]) => edgeLayer.appendChild(svg("line", { "stroke-width": Math.min(1 + weight / 2, 5) })));
  const most = new Set([...nodes].sort((a, b) => b.count - a.count).slice(0, LABELS_SHOWN).map((node) => node.id));
  const groups = nodes.map((node) => {
    const radius = 5 + Math.min(Math.sqrt(node.count) * 3, 18);
    const group = svg("g", { class: `memory-map-node ${node.kind}${node.match ? " match" : ""}${most.has(node.id) ? " labelled" : ""}`,
      tabindex: 0, role: "button", "aria-label": describe(node) });
    const title = svg("title");
    title.textContent = describe(node);
    const label = svg("text", { x: radius + 3, y: 4 });
    const name = labelOf(node);
    label.textContent = name.length > 28 ? `${name.slice(0, 27)}…` : name;
    group.append(title, svg("circle", { r: radius }), label);
    group.addEventListener("click", () => onSelect(node));
    group.addEventListener("keydown", (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); onSelect(node); } });
    return nodeLayer.appendChild(group);
  });
  const paint = () => {
    links.forEach(([i, j], index) => {
      const line = lines[index];
      line.setAttribute("x1", points[i].x.toFixed(1)); line.setAttribute("y1", points[i].y.toFixed(1));
      line.setAttribute("x2", points[j].x.toFixed(1)); line.setAttribute("y2", points[j].y.toFixed(1));
    });
    groups.forEach((group, index) => group.setAttribute("transform", `translate(${points[index].x.toFixed(1)},${points[index].y.toFixed(1)})`));
  };
  let done = 0;
  let frame = 0;
  const run = () => {
    for (let count = 0; count < STEPS_PER_FRAME && done < STEPS; count += 1, done += 1) step(points, links);
    paint();
    if (done < STEPS) frame = requestAnimationFrame(run);
  };
  if (motionReduced()) {                          // reduced motion: the layout settles at once, shown still
    for (; done < STEPS; done += 1) step(points, links);
    paint();
  } else {
    paint();
    frame = requestAnimationFrame(run);
  }
  enablePanZoom(root);
  host.replaceChildren(el("div.memory-map-canvas", {}, [root]));
  return {
    /** Marks the selected node and the edges that touch it. */
    select(id) {
      const chosen = position.get(id);
      groups.forEach((group, index) => group.classList.toggle("selected", index === chosen));
      links.forEach(([i, j], index) => lines[index].classList.toggle("near", i === chosen || j === chosen));
    },
    stop() { cancelAnimationFrame(frame); },
  };
}
