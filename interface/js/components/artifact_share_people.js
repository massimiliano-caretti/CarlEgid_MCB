// @ts-check
/**
 * The "People" part of the share dialog (artifact_share.js): the accounts of this CarlEgid the artifact is shared with
 * (engine/assistant/artifacts/members.py), each with its role picker and Remove (revoked at once: his key stops opening
 * the page), and "Add a person" with the role to give. The list offers only the accounts the owner already knows
 * (shared with before, who shared with him, project members, who commented: the owner, 2026-11-16); any other account
 * is found by its EXACT name or username ("Find"), never by browsing every account.
 *
 *   viewer     opens it, its versions and source, and saves a copy
 *   commenter  also writes comments
 *   editor     also publishes new versions (the panel, the page's own Save, a restore)
 */

import { mark, t } from "../i18n/index.js";
import { el, icon } from "../utils/dom.js";
import { LUCIDE } from "../utils/lucide_icons.js";
import { showToast } from "./toast.js";
import { artifactsApi } from "./artifacts_api.js";

export const ROLES = [["viewer", mark("Can view")], ["commenter", mark("Can comment")], ["editor", mark("Can edit")]];
export const DEFAULT_ROLE = "viewer";

/** A <select> of the roles. @param {string} role @param {(role: string) => void} onChange @param {string} label */
export function rolePicker(role, onChange, label) {
  const select = el("select.artifact-role", { "aria-label": label, onchange: () => onChange(select.value) },
    ROLES.map(([value, text]) => el("option", { value, text: t(text), selected: value === role })));
  return select;
}

/** The people to offer: the known ones, then those found by name (once each). @param {any[]} known @param {any[]} found */
export function offered(known, found) {
  const seen = new Set();
  return [...(found || []), ...(known || [])].filter((person) => person?.user_id && !seen.has(person.user_id) && seen.add(person.user_id));
}

/**
 * Draws the part into `section` (and again after every change).
 * @param {HTMLElement} section
 * @param {{client: any, artifact: {id: string}, onChanged?: () => void}} options
 */
export async function renderPeople(section, { client, artifact, onChanged }) {
  const heading = el("h3.artifact-share-heading", { text: t("People") });
  section.replaceChildren(heading, el("p.muted", { text: t("Loading...") }));
  /** @type {{members: any[], candidates: any[], found: any[], looked: string}} */
  let state;
  try {
    const answer = await artifactsApi.members(client, artifact.id);
    state = { members: answer?.members || [], candidates: answer?.candidates || [], found: [], looked: "" };
  } catch (error) {
    section.replaceChildren(heading, el("p.error-box", { text: error.message }));
    return;
  }
  const act = async (call, done) => {
    try {
      const answer = await call();
      state = { ...state, members: answer?.members || [], candidates: answer?.candidates || [],
        found: (state.found || []).filter((person) => !(answer?.members || []).some((member) => member.user_id === person.user_id)) };
    } catch (error) { showToast(error.message, { error: true }); return; }
    if (done) showToast(done);
    onChanged?.();
    draw();
  };
  const look = async (name) => {
    const wanted = name.trim();
    if (!wanted) return;
    try {
      const answer = await artifactsApi.members(client, artifact.id, wanted);
      state = { ...state, found: answer?.found || [], looked: wanted };
    } catch (error) { showToast(error.message, { error: true }); return; }
    if (!state.found.length) showToast(t("No account is named exactly \"{name}\"", { name: wanted }), { error: true });
    draw();
  };
  const draw = () => {
    const rows = state.members.map((member) => el("li.artifact-person", { "data-user": member.user_id }, [
      el("span.artifact-person-avatar", { "aria-hidden": "true", text: (member.display_name || "?").slice(0, 1).toUpperCase() }),
      el("span.artifact-person-name", { text: member.display_name || t("Account") }),
      rolePicker(member.role, (role) => act(() => artifactsApi.setMember(client, artifact.id, member.user_id, role)),
        t("Role of {name}", { name: member.display_name || "" })),
      el("button.artifact-tool.compact", { type: "button", title: t("Remove {name}", { name: member.display_name || "" }),
        "aria-label": t("Remove {name}", { name: member.display_name || "" }),
        onclick: () => act(() => artifactsApi.removeMember(client, artifact.id, member.user_id),
          t("{name} can no longer open it", { name: member.display_name || "" })) }, [icon(LUCIDE.x)]),
    ]));
    const people = offered(state.candidates, state.found);
    const person = el("select.artifact-person-pick", { "aria-label": t("Person to add") }, [
      el("option", { value: "", text: people.length ? t("Choose a person…") : t("Nobody you know yet: find an account by its name") }),
      ...people.map((candidate) => el("option", { value: candidate.user_id, text: candidate.display_name || t("Account"),
        selected: state.found.length === 1 && state.found[0].user_id === candidate.user_id }))]);
    let role = DEFAULT_ROLE;
    const add = el("button.button.small.primary", { type: "button", text: t("Add"), disabled: !person.value,
      onclick: () => person.value && act(() => artifactsApi.setMember(client, artifact.id, person.value, role), t("Shared")) });
    person.addEventListener("change", () => { add.disabled = !person.value; });
    const name = el("input.artifact-person-find", { type: "search", value: state.looked, placeholder: t("Exact name or username"),
      "aria-label": t("Find an account by its exact name or username"),
      onkeydown: (event) => { if (event.key === "Enter") { event.preventDefault(); look(name.value); } } });
    section.replaceChildren(heading,
      el("p.muted", { text: t("Give access to accounts of this CarlEgid: they find it in \"Shared with you\", even while the link is private.") }),
      rows.length ? el("ul.artifact-people", {}, rows) : el("p.muted.artifact-people-empty", { text: t("Not shared with anybody yet.") }),
      el("div.artifact-person-add", {}, [person, rolePicker(role, (value) => { role = value; }, t("Role to give")), add]),
      el("div.artifact-person-add.find", {}, [name, el("button.button.small", { type: "button", text: t("Find"),
        onclick: () => look(name.value) })]),
      el("p.muted.small", { text: t("The list shows the people you already share with or work with; anyone else: type the exact name or username.") }));
  };
  draw();
}
