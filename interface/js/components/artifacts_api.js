// @ts-check
/**
 * Artifacts ("Artefatti", docs/ARTIFACTS.md §3): the calls of the interface to /api/artifacts and the helpers that
 * read their answers. Every call goes through client.request (engine_client.js is at its size limit: no new methods
 * there). The readers accept the record alone or wrapped ({artifact}, {artifacts}, {versions}), so a small change of
 * the envelope does not break the page.
 *
 *   list       GET    /api/artifacts?scope=&kind=&q=&pinned=&conversation_id=   the gallery, the pinned ones, a chat's
 *                      (scope everything = the user's own + those shared with him; with_me = shared with him only)
 *   kinds      GET    /api/artifacts/kinds                        the kinds this engine stores (the create tiles)
 *   openShared POST   /api/artifacts/shared {link}                another account's shared artifact by its link
 *   forgetShared DELETE /api/artifacts/shared/{id}                out of "Shared with you"
 *   grants / decideConnector   GET .../runtime/connectors, PUT .../runtime/permissions/connectors/{name}
 *   publishCapabilities        PUT /api/artifacts/{id} {capabilities, label}: a connector attached by the owner
 *   create     POST   /api/artifacts {title, kind, description, files}   an example copied ("Use as a base")
 *   examples   GET    /api/artifacts/examples                     the examples CarlEgid ships (the Inspiration tab)
 *   get        GET    /api/artifacts/{id}                         the record + its versions
 *   restore    POST   /api/artifacts/{id}/restore {version}       a restore is a new version
 *   diff       GET    /api/artifacts/{id}/versions/{n}/diff?against=m
 *   pin/unpin  POST   /api/artifacts/{id}/pin | /unpin
 *   share      POST   /api/artifacts/{id}/share {visibility[, rotate]}
 *   remove     DELETE /api/artifacts/{id}                         only after the interface's confirmation
 *   files      GET    /api/artifacts/{id}/files[?version=n]
 *   source     GET    /api/artifacts/{id}/source[?version=n&path=p] one file's text as stored (the Code view, Copy)
 *   exportAs   GET    /api/artifacts/{id}/export?format=[&version=n]
 *   sharing with accounts, the link, folders, copies (routes/files/artifact_collab.py):
 *   members / setMember / removeMember   GET | PUT {role} | DELETE /api/artifacts/{id}/members[/{user}]
 *   setLink    PUT    /api/artifacts/{id}/link {shared_version?, embed?, embed_origins?}
 *   setFolder  PUT    /api/artifacts/{id}/folder {folder};  folders  GET /api/artifacts/folders
 *   copy       POST   /api/artifacts/{id}/copy {title, key?}   "Save a copy" (key: the share link's token)
 *   canvasCopy GET    /api/artifacts/canvas/{document_id}     the artifact an old canvas document was copied into
 *   diffStats  the diff answer itself ({added, removed, diff}): the "n lines changed" note
 * The page itself is served at /a/<id>/ (a version at /a/<id>/v/<n>/), framed in a sandboxed iframe, from the
 * artifacts origin (runtime-config artifacts_url, docs/ARTIFACTS.md §2) when it is on: artifactAddress, frameSandbox.
 */

import { RUNTIME } from "../config.js";
import { mark } from "../i18n/index.js";
import { appState } from "../state/app_state.js";
import { LUCIDE } from "../utils/lucide_icons.js";

/** The kinds of §5 with their label and Lucide icon (24x24 line markup). "page" is the default. */
export const KINDS = {
  page: { label: mark("Page"), icon: LUCIDE.appWindow },
  document: { label: mark("Document"), icon: LUCIDE.fileText },
  slides: { label: mark("Slides"), icon: LUCIDE.presentation },
  dashboard: { label: mark("Dashboard"), icon: LUCIDE.layoutDashboard },
  design: { label: mark("Design"), icon: LUCIDE.palette },
  react: { label: mark("React"), icon: LUCIDE.atom },
  mermaid: { label: mark("Diagram"), icon: LUCIDE.workflow },
  svg: { label: mark("SVG"), icon: LUCIDE.penTool },
  code: { label: mark("Code"), icon: LUCIDE.fileCode },
  spreadsheet: { label: mark("Spreadsheet"), icon: LUCIDE.sheet },
  whiteboard: { label: mark("Whiteboard"), icon: LUCIDE.shapes },
  voice: { label: mark("Voice"), icon: LUCIDE.audioLines },
  tracker: { label: mark("List"), icon: LUCIDE.listTodo },
  quiz: { label: mark("Quiz"), icon: LUCIDE.graduationCap },
  infographic: { label: mark("Infographic"), icon: LUCIDE.chartColumn },
  conceptmap: { label: mark("Concept map"), icon: LUCIDE.network },
  timeline: { label: mark("Timeline"), icon: LUCIDE.history },
  form: { label: mark("Form / calculator"), icon: LUCIDE.calculator },
  board: { label: mark("Board"), icon: LUCIDE.squareKanban },
  projectmap: { label: mark("Project map"), icon: LUCIDE.gitFork },
  audiosummary: { label: mark("Audio summary"), icon: LUCIDE.audioLines },
  explainer: { label: mark("Animated explanation"), icon: LUCIDE.squarePlay },
  notebook: { label: mark("CodiCEBook"), icon: LUCIDE.notebook },
};

/** The kind of a record ("page" when missing or unknown). */
export function kindOf(artifact) {
  return KINDS[artifact?.kind] ? artifact.kind : "page";
}

const enc = encodeURIComponent;

/** True when the user may publish versions: the owner, or an account it is shared with as an editor. */
export function canEdit(artifact) {
  return isMine(artifact) || artifact?.role === "editor";
}

/** True when the user may write comments (a member with the role viewer may not). */
export function canComment(artifact) {
  return artifact?.role !== "viewer";
}

/** True when the signed-in user owns the record (only the owner shares, restores and deletes; the engine checks too). */
export function isMine(artifact, userId = appState.get("user")?.id) {
  if (artifact?.is_owner === false || artifact?.can_edit === false) return false;
  if (artifact?.is_owner === true) return true;
  return !(artifact?.user_id && userId && String(artifact.user_id) !== String(userId));
}

/** The query string of the gallery list (empty values left out). */
export function listQuery({ scope = "", kind = "", q = "", pinned = false, conversation_id = "", folder = null } = {}) {
  const parts = [];
  if (scope) parts.push(`scope=${enc(scope)}`);
  if (kind) parts.push(`kind=${enc(kind)}`);
  if (q && q.trim()) parts.push(`q=${enc(q.trim())}`);
  if (pinned) parts.push("pinned=true");
  if (conversation_id) parts.push(`conversation_id=${enc(conversation_id)}`);
  if (typeof folder === "string") parts.push(`folder=${enc(folder)}`);
  return parts.length ? `?${parts.join("&")}` : "";
}

/** The records of a list answer: an array, or {artifacts: [...]} / {items: [...]}. */
export function readList(answer) {
  const items = Array.isArray(answer) ? answer : (answer?.artifacts || answer?.items || []);
  return items.filter((item) => item && typeof item === "object" && item.id);
}

/** {artifact, versions} of a GET /api/artifacts/{id} answer (the record alone, or wrapped). */
export function readRecord(answer) {
  const artifact = answer?.artifact && typeof answer.artifact === "object" ? answer.artifact : answer;
  const versions = (answer?.versions || artifact?.versions || []).filter((v) => v && Number.isFinite(Number(v.version)));
  versions.sort((a, b) => Number(b.version) - Number(a.version));     // the newest first
  return { artifact, versions };
}

/** The files of a /files answer: [{path, size, type}]. */
export function readFiles(answer) {
  const files = Array.isArray(answer) ? answer : (answer?.files || []);
  return files.filter((file) => file && typeof file.path === "string" && file.path);
}

/** The text of a diff answer: a string, {diff}, {text} or {lines: [string | {op, text}]}. */
export async function readDiff(answer) {
  if (typeof answer === "string") return answer;
  if (answer && typeof answer.text === "function") return answer.text();        // a Response (text/plain)
  if (typeof answer?.diff === "string") return answer.diff;
  if (typeof answer?.text === "string") return answer.text;
  if (Array.isArray(answer?.lines)) {
    const signs = { add: "+", added: "+", "+": "+", remove: "-", removed: "-", del: "-", "-": "-" };
    return answer.lines.map((line) => (typeof line === "string" ? line : `${signs[line?.op] || " "}${line?.text ?? ""}`)).join("\n");
  }
  return "";
}

/** The path of a file inside an artifact, each segment escaped (the slashes kept). */
export function encodePath(path) {
  return String(path).split("/").map(enc).join("/");
}

/** The served address of the page (or of one of its files) of a version; null version = the current one. */
export function pagePath(id, version = null, file = "") {
  return `/a/${enc(id)}/${version ? `v/${enc(version)}/` : ""}${file ? encodePath(file) : ""}`;
}

/** The artifacts origin (scheme://host:port of runtime-config artifacts_url), "" when it is off. */
export function artifactsOrigin(client = null) {
  const configured = String(client?.artifactsUrl ?? RUNTIME.artifacts_url ?? "");
  try {
    const origin = configured ? new URL(configured).origin : "";
    return /^https?:/.test(origin) && origin !== location.origin ? origin : "";
  } catch (_) { return ""; }
}

/** The absolute address of a page path (/a/...): on the artifacts origin when it is on, else at the engine. */
export function artifactAddress(client, path) {
  const text = String(path || "");
  if (/^https?:\/\//.test(text)) return text;
  const origin = artifactsOrigin(client);
  return origin && text.startsWith("/a/") ? origin + text : client.url(text);
}

/**
 * The sandbox of a frame on `src`. A page of the artifacts origin gets allow-same-origin: that is the ARTIFACTS
 * origin, another origin than the interface (another port), so it still cannot reach the interface, its storage or
 * the session token, while the browser's HTTP cache keeps its libraries (an opaque origin gets a throw-away cache).
 * Anything else (the artifacts origin off: the page at the engine's or interface's own address) stays opaque.
 */
export function frameSandbox(client, src, opaque = "allow-scripts") {
  const origin = artifactsOrigin(client);
  try {
    if (origin && new URL(src, location.href).origin === origin) return OWN_ORIGIN_SANDBOX;
  } catch (_) { /* not an address */ }
  return opaque;
}
export const OWN_ORIGIN_SANDBOX = "allow-scripts allow-same-origin allow-popups allow-modals allow-downloads allow-forms";

export const DOWNLOADS_PARAMETER = "carlegid-downloads";      // = runtime/bridge.py DOWNLOADS_PARAMETER
/**
 * The frame's address, told in its fragment that no download can start in it when its sandbox has no
 * allow-downloads (Chrome drops one without a word there): the page then says so instead of claiming a download
 * (bridge.py: carlegid.downloads false; the kinds' download helpers read the fragment too). The sandbox is never widened.
 * @param {string} src
 * @param {string} sandbox
 */
export function markDownloads(src, sandbox) {
  if (!src) return src;
  const [address, fragment = ""] = String(src).split("#", 2);
  const kept = fragment.split("&").filter((part) => part && !part.startsWith(`${DOWNLOADS_PARAMETER}=`));
  const parts = String(sandbox || "").split(/\s+/).includes("allow-downloads") ? kept : [...kept, `${DOWNLOADS_PARAMETER}=off`];
  return parts.length ? `${address}#${parts.join("&")}` : address;
}

/**
 * The address the frame loads. The session token never goes in it: the page runs untrusted code and can read its own
 * address. The engine gives the address to frame (a short-lived view link) as frame_url / url when it needs one; an
 * older version is framed under the same key (view_url + v/<n>/: the artifacts origin accepts no session).
 */
export function frameUrl(client, artifact, version = null) {
  const current = !version || Number(version) === Number(artifact?.current_version);
  const keyed = String(artifact?.view_url || "").match(/^(?:https?:\/\/[^/]+)?\/a\/[^/]+\/@[^/]+\/$/);
  const given = current ? (artifact?.frame_url || artifact?.url) : keyed ? `${keyed[0]}v/${enc(version)}/` : null;
  if (typeof given === "string" && /^https?:\/\//.test(given)) return given;
  if (typeof given === "string" && given.startsWith("/") && !given.startsWith("//")) return artifactAddress(client, given);
  return artifactAddress(client, pagePath(artifact.id, current ? null : version));
}

function sourceQuery(version, path) {
  const parts = [version ? `version=${enc(version)}` : "", path ? `path=${enc(path)}` : ""].filter(Boolean);
  return parts.length ? `?${parts.join("&")}` : "";
}

/** The calls (client.request only: engine_client.js is at its size limit). */
export const artifactsApi = {
  list: (client, filters) => client.request(`/api/artifacts${listQuery(filters)}`).then(readList),
  create: (client, body) => client.request("/api/artifacts", { method: "POST", body }),
  examples: (client) => client.request("/api/artifacts/examples").then((answer) => (Array.isArray(answer?.examples) ? answer.examples : [])),
  get: (client, id) => client.request(`/api/artifacts/${enc(id)}`).then(readRecord),
  restore: (client, id, version) => client.request(`/api/artifacts/${enc(id)}/restore`, { method: "POST", body: { version: Number(version) } }),
  diff: (client, id, version, against) => client.request(`/api/artifacts/${enc(id)}/versions/${enc(version)}/diff?against=${enc(against)}`).then(readDiff),
  pin: (client, id, pinned) => client.request(`/api/artifacts/${enc(id)}/${pinned ? "pin" : "unpin"}`, { method: "POST" }),
  share: (client, id, visibility, rotate = false) => client.request(`/api/artifacts/${enc(id)}/share`,
    { method: "POST", body: rotate ? { visibility, rotate: true } : { visibility } }),
  remove: (client, id) => client.request(`/api/artifacts/${enc(id)}`, { method: "DELETE" }),
  files: (client, id, version = null) => client.request(`/api/artifacts/${enc(id)}/files${version ? `?version=${enc(version)}` : ""}`).then(readFiles),
  source: (client, id, version = null, path = "") => client.request(`/api/artifacts/${enc(id)}/source${sourceQuery(version, path)}`),
  exportAs: (client, id, format, version = null) => client.request(`/api/artifacts/${enc(id)}/export?format=${enc(format)}${version ? `&version=${enc(version)}` : ""}`),
  kinds: (client) => client.request("/api/artifacts/kinds").then((answer) => (Array.isArray(answer?.kinds) ? answer.kinds : [])),
  openShared: (client, link) => client.request("/api/artifacts/shared", { method: "POST", body: { link: String(link || "").trim() } }),
  forgetShared: (client, id) => client.request(`/api/artifacts/shared/${enc(id)}`, { method: "DELETE" }),
  grants: (client, id) => client.request(`/api/artifacts/${enc(id)}/runtime/connectors`).then((answer) => answer?.connectors || []),
  decideConnector: (client, id, name, allowed, shared = null) => client.request(`/api/artifacts/${enc(id)}/runtime/permissions/connectors/${enc(name)}`,
    { method: "PUT", body: shared === null ? { allowed } : { allowed, shared } }),
  diffStats: (client, id, version, against) => client.request(`/api/artifacts/${enc(id)}/versions/${enc(version)}/diff?against=${enc(against)}`),
  members: (client, id, find = "") => client.request(`/api/artifacts/${enc(id)}/members${find ? `?find=${enc(find)}` : ""}`),
  setMember: (client, id, user, role) => client.request(`/api/artifacts/${enc(id)}/members/${enc(user)}`, { method: "PUT", body: { role } }),
  removeMember: (client, id, user) => client.request(`/api/artifacts/${enc(id)}/members/${enc(user)}`, { method: "DELETE" }),
  setLink: (client, id, settings) => client.request(`/api/artifacts/${enc(id)}/link`, { method: "PUT", body: settings }),
  setFolder: (client, id, folder) => client.request(`/api/artifacts/${enc(id)}/folder`, { method: "PUT", body: { folder: String(folder || "") } }),
  folders: (client) => client.request("/api/artifacts/folders").then((answer) => (Array.isArray(answer?.folders) ? answer.folders : [])),
  copy: (client, id, title, key = "") => client.request(`/api/artifacts/${enc(id)}/copy`, { method: "POST", body: key ? { title, key } : { title } }),
  publishCapabilities: (client, id, capabilities, label = "") => client.request(`/api/artifacts/${enc(id)}`,
    { method: "PUT", body: { files: [], capabilities, label } }),
  /** The document artifact an old canvas document was copied into: {artifact_id} (null: none the caller may open). */
  canvasCopy: (client, id) => client.request(`/api/artifacts/canvas/${enc(id)}`),
  /** The owner's "What is left" page: TODO_LIST.md published again -> {artifact, changed, created, items}. */
  refreshTodo: (client, language = "") => client.request("/api/artifact-todo", { method: "POST", body: { language } }),
};

/** The bytes of an export answer ({ok, base64, media_type}) as a Blob. */
export function exportBlob(answer) {
  const raw = atob(String(answer?.base64 || ""));
  const bytes = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i += 1) bytes[i] = raw.charCodeAt(i);
  return new Blob([bytes], { type: answer?.media_type || "application/octet-stream" });
}

/** Tells the sidebar and the gallery that the artifacts changed (pin, delete, restore, share). */
export function announceChange(detail = {}) {
  if (typeof document !== "undefined" && typeof document.dispatchEvent === "function") {
    document.dispatchEvent(new CustomEvent("carlegid:artifacts-changed", { detail }));
  }
}

/** A date as the interface shows it ("" when missing or not a date). */
export function shortDate(iso, locale = undefined) {
  if (!iso) return "";
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? "" : date.toLocaleDateString(locale, { year: "numeric", month: "short", day: "numeric" });
}

/** @type {[Intl.RelativeTimeFormatUnit, number][]} */
const RELATIVE_STEPS = [["year", 31_536_000], ["month", 2_592_000], ["week", 604_800], ["day", 86_400], ["hour", 3600], ["minute", 60]];

/** "2 days ago", in the interface's language ("" when missing or not a date); under a minute: "now". */
export function relativeTime(iso, locale = undefined, now = Date.now()) {
  const time = Date.parse(iso || "");
  if (Number.isNaN(time)) return "";
  const seconds = Math.round((time - now) / 1000);
  const format = new Intl.RelativeTimeFormat(locale, { numeric: "auto" });
  for (const [unit, size] of RELATIVE_STEPS) {
    if (Math.abs(seconds) >= size) return format.format(Math.round(seconds / size), unit);
  }
  return format.format(0, "second");
}
