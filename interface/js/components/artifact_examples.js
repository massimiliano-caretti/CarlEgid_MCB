// @ts-check
/**
 * The "Inspiration" tab of the artifacts page (artifacts_page.js): the examples CarlEgid ships
 * (engine/assistant/artifacts/examples, GET /api/artifacts/examples), each with a live miniature of its page
 * (/a/_example/<name>/: the same sandbox and policy as a stored artifact, no runtime capabilities).
 *
 *   filterExamples(list, {q, kind})   what the search and the kind filter leave
 *   openExample(client, example)      the example shown large, with two actions:
 *       Use as a base        a copy among the user's own artifacts (POST /api/artifacts), then opened full screen
 *       Customize in chat    a new chat whose composer asks for something like it (nothing is sent on its own)
 */

import { mark, t } from "../i18n/index.js";
import { kindText } from "./artifact_noun.js";
import { el, icon } from "../utils/dom.js";
import { LUCIDE } from "../utils/lucide_icons.js";
import { openDialog } from "./dialog.js";
import { showToast } from "./toast.js";
import { KINDS, announceChange, artifactAddress, artifactsApi, kindOf } from "./artifacts_api.js";
import { startChatWith } from "./artifact_chat_actions.js";

/** The sandbox of an example shown large: CarlEgid's own shipped page, so its Save / SVG / audio downloads may start
 * (allow-downloads); still opaque, nothing else (a stored page of another account never gets allow-downloads). */
export const EXAMPLE_SANDBOX = "allow-scripts allow-downloads";

/** The examples the search (title, description, kind label) and the kind filter keep. */
export function filterExamples(list, { q = "", kind = "" } = {}) {
  const words = String(q || "").trim().toLowerCase();
  return (list || []).filter((example) => {
    if (kind && kindOf(example) !== kind) return false;
    if (!words) return true;
    const text = [t(example.title || ""), t(example.description || ""), t(KINDS[kindOf(example)].label)].join(" ").toLowerCase();
    return text.includes(words);
  });
}

// The request names the example's kind as the user knows it (artifact_noun.js); the kind also goes in the composer's
// output choice (startChatWith), so a document, a diagram, code or an SVG image is still made as an artifact
const LIKE_EXAMPLE = {
  applice: mark("Make me an AppliCE like the example \"{title}\" ({description}), changed like this: "),
  document: mark("Make me a document like the example \"{title}\" ({description}), changed like this: "),
  diagram: mark("Make me a diagram like the example \"{title}\" ({description}), changed like this: "),
  code: mark("Write me code like the example \"{title}\" ({description}), changed like this: "),
  svg: mark("Make me an SVG image like the example \"{title}\" ({description}), changed like this: "),
};

/** The request "Customize in chat" puts in the new chat's composer. */
export function exampleRequest(example) {
  return kindText(example, LIKE_EXAMPLE,
    { title: t(example.title || ""), description: t(example.description || "") });
}

/** The body of the copy: the example's sources under the user's language title. */
export function copyBody(example) {
  return { title: t(example.title || ""), description: t(example.description || ""), kind: example.kind || "page",
    files: (example.files || []).map((file) => (typeof file.base64 === "string"
      ? { path: file.path, base64: file.base64 } : { path: file.path, content: file.content })) };
}

/**
 * Opens an example large.
 * @param {any} client
 * @param {any} example
 * @param {{onCopied?: (artifact: any) => void}} [options]
 */
export function openExample(client, example, { onCopied } = {}) {
  const kind = KINDS[kindOf(example)];
  const { close, body, footer, dialog } = openDialog(/** @type {any} */ ({ title: t(example.title || ""), wide: true }));
  dialog.classList.add("artifact-example-dialog");
  body.classList.add("artifact-example-body");
  body.append(
    el("p.artifact-example-lead", {}, [el("span.artifact-example-kind", {}, [icon(kind.icon), t(kind.label)]),
      el("span", { text: t(example.description || "") })]),
    el("iframe.artifact-example-frame", { src: artifactAddress(client, example.frame_url), sandbox: EXAMPLE_SANDBOX,
      referrerpolicy: "no-referrer", title: t("Example: {title}", { title: t(example.title || "") }) }),
  );
  const useAsBase = el("button.button.primary.artifact-example-use", { type: "button", onclick: async () => {
    useAsBase.disabled = true;
    try {
      const created = await artifactsApi.create(client, copyBody(example));
      const record = created?.artifact || created;
      showToast(t("Added to your Showcase"));
      close();
      announceChange({ id: record?.id });
      onCopied?.(record);
    } catch (error) {
      useAsBase.disabled = false;
      showToast(error.message, { error: true });
    }
  } }, [icon(LUCIDE.copy), el("span", { text: t("Use as a base") })]);
  footer.append(
    el("button.button.artifact-example-chat", { type: "button", onclick: () => { close(); startChatWith(exampleRequest(example), kindOf(example)); } },
      [icon(LUCIDE.messageSquarePlus), el("span", { text: t("Customize in chat") })]),
    useAsBase,
  );
  return { close, dialog };
}
