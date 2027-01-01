/**
 * Team card (team_task, engine/agents/specialists/team_mode.py): the roles of a team task, in order, with their
 * outcome (explorer, implementers with their file ownership, tester, verification, reviewer, merge),
 * the review findings and ownership conflicts, then the changes (the Arena card of the team record:
 * when the team did not merge them, the user can still apply or discard them there).
 */

import { mark, t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { renderArenaCard } from "./arena_card.js";

const ROLE_STATUS = {
  pending: mark("waiting"), running: mark("running"), done: mark("done"), failed: mark("failed"), skipped: mark("skipped"),
};

export function renderTeamCard(attachment, client) {
  const roles = (attachment.roles || []).map((role) => el(`li.team-role.${role.status || "pending"}`, {}, [
    el("strong", { text: role.label }),
    el("span.team-role-status", { text: t(ROLE_STATUS[role.status] || role.status || "") }),
    role.summary ? el("span.muted", { text: role.summary.length > 220 ? `${role.summary.slice(0, 220)}...` : role.summary }) : null,
  ]));
  const parts = (attachment.parts || []).length
    ? el("p.muted", { text: t("File ownership: {parts}", {
      parts: attachment.parts.map((part) => `${part.name} → ${(part.files || []).join(", ")}`).join("; ") }) })
    : null;
  const conflicts = (attachment.conflicts || []).length
    ? el("ul.team-conflicts", {}, attachment.conflicts.map((item) => el("li", { text: item }))) : null;
  const findings = (attachment.findings || []).length
    ? el("ul.team-findings", {}, attachment.findings.map((finding) => el("li", {
      text: `[${finding.severity}] ${finding.message} (${finding.evidence})${finding.verification === "unverified" ? ` · ${t("not confirmed")}` : ""}`,
    }))) : null;
  const card = el("div.team-card", {}, [
    el("div.team-header", {}, [
      el("strong", { text: t("Team task") }),
      el(`span.team-outcome${attachment.merged ? ".merged" : ""}`, { text: attachment.merged ? t("merged") : t("not merged") }),
    ]),
    el("p.team-goal", { text: attachment.goal || "" }),
    parts,
    el("ol.team-roles", {}, roles),
    conflicts,
    findings,
    attachment.message ? el("p.team-message", { text: attachment.message }) : null,
  ]);
  if (attachment.arena_id) card.append(renderArenaCard({ arena_id: attachment.arena_id, arena_kind: "team" }, client));
  return card;
}
