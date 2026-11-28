// @ts-check
/**
 * The Model Arena's leaderboard (model_arena_page.js puts it above the win table; engine/llm/model_arena/ratings.py):
 * Bradley-Terry ratings on the Elo scale, each with its 95% interval and the votes behind it. Fetched when the page
 * opens (after it is drawn, never blocking it) and after each vote; nothing at start-up. Below the vote gate it says
 * how many more votes are needed instead of a rating that would mean nothing.
 *
 * Accessible tables: a caption, header cells with their scope, numbers right-aligned; the interval reads "±N" on
 * screen and its full range for a screen reader. No colour carries meaning.
 */

import { t } from "../i18n/index.js";
import { el } from "../utils/dom.js";
import { arenaApi } from "./model_arena_api.js";

const COUNTED = { auto: null, blind: true, all: false };

/** The box: which votes to count, and the leaderboard; refresh() fetches it again (one request). */
export function ratingsBox(client) {
  const picker = el("select.arena-input", { name: "ratings_votes" }, [
    el("option", { value: "auto", text: t("Blind votes when there are enough, otherwise all") }),
    el("option", { value: "blind", text: t("Blind votes only") }),
    el("option", { value: "all", text: t("All votes") })]);
  const body = el("div.arena-ratings-body", { "aria-live": "polite" });
  const element = el("div.arena-ratings", {}, [
    el("label.arena-field.arena-ratings-picker", {}, [el("span.arena-field-label", { text: t("Votes counted") }), picker]), body]);
  let asked = 0;                                          // only the latest answer is drawn
  const refresh = async () => {
    const mine = ++asked;
    try {
      const answer = await arenaApi.ratings(client, COUNTED[picker.value] ?? null);
      if (mine === asked) body.replaceChildren(ratingsView(answer));
    } catch (error) {
      if (mine === asked) body.replaceChildren(el("p.arena-empty", { text: error.message }));
    }
  };
  picker.addEventListener("change", refresh);
  return { element, refresh };
}

/** Which votes the ratings count. */
function basis(r) {
  if (r.blind_only) return t("Counted: the {count} blind votes", { count: r.votes });
  if (r.auto && r.blind_votes) return t("Counted: all {count} votes, blind or not (the {blind} blind votes are not enough on their own)",
    { count: r.votes, blind: r.blind_votes });
  return t("Counted: all {count} votes, blind or not", { count: r.votes });
}

/** One group's table: rank, model, rating, 95% interval, votes. */
function ratingsTable(rows, caption) {
  const head = el("tr", {}, [t("Rank"), t("Model"), t("Rating"), t("95% interval"), t("Votes")].map((name, i) =>
    el(i === 1 ? "th" : "th.num", { scope: "col", text: name })));
  const body = rows.map((row, i) => el("tr", {}, [
    el("td.num", { text: String(i + 1) }),
    el("th", { scope: "row", text: row.name }),
    el("td.num", { text: String(row.rating) }),
    el("td.num", {}, [el("span", { "aria-hidden": "true", text: `±${row.ci}` }),
      el("span.visually-hidden", { text: t("from {low} to {high}", { low: row.ci_low, high: row.ci_high }) })]),
    el("td.num", { text: String(row.votes) }),
  ]));
  return el("table.arena-ratings-table", {}, [el("caption", { text: caption }), el("thead", {}, [head]), el("tbody", {}, body)]);
}

/** The leaderboard of one answer of GET /api/model-arena/ratings. */
export function ratingsView(r) {
  if (!r || !Array.isArray(r.models)) return el("p.arena-empty", { text: t("No ratings yet") });
  const parts = [el("p.arena-ratings-basis", { text: basis(r) })];
  if (!r.ready) {
    parts.push(el("p.arena-ratings-gate", { text: t("The ratings need {count} more votes: at least {total} votes, and {each} for each rated model. Until then the win table below counts them.",
      { count: r.votes_needed, total: r.min_votes, each: r.min_votes_per_model }) }));
    return el("div", {}, parts);
  }
  const groups = new Map();
  for (const row of r.models) if (row.rating !== null && row.rating !== undefined) {
    if (!groups.has(row.group)) groups.set(row.group, []);
    groups.get(row.group).push(row);
  }
  [...groups.values()].forEach((rows, i) => parts.push(ratingsTable(rows, i === 0
    ? t("Ratings: a Bradley-Terry fit of all the votes, on the Elo scale (mean 1000)")
    : t("Rated apart: never compared, directly or through other models, with the models above"))));
  const unrated = r.models.filter((row) => row.rating === null || row.rating === undefined).map((row) => (row.votes_needed
    ? t("{name} ({count} more votes)", { name: row.name, count: row.votes_needed })
    : t("{name} (not yet compared with another rated model)", { name: row.name })));
  if (unrated.length) parts.push(el("p.arena-ratings-note", { text: `${t("Not rated yet:")} ${unrated.join(", ")}` }));
  parts.push(el("p.arena-ratings-note", { text: t("A tie counts as half a win. The order of the votes does not change the ratings; the interval comes from {count} resamples of the votes.",
    { count: r.resamples }) }));
  return el("div", {}, parts);
}
