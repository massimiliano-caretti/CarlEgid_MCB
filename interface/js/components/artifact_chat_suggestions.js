// @ts-check
/**
 * The suggestion chips of the chat inside an artifact (artifact_chat_pane.js), per kind: short requests the local
 * model gets right with the kind's edit operations (engine/assistant/artifacts/edits). A chip whose text ends with
 * "…" puts it in the message box to be finished; the others are sent at once. Every label is a t() string.
 */

import { mark, t } from "../i18n/index.js";

/** @type {Record<string, string[]>} */
export const SUGGESTIONS = {
  slides: [mark("Add a slide about…"), mark("Change the theme to dark"), mark("Make it more concise"), mark("Add speaker notes")],
  spreadsheet: [mark("Add a column…"), mark("Make a chart of…"), mark("Add the totals"), mark("Format the prices as euro")],
  document: [mark("Rewrite it in a formal tone"), mark("Add a table of contents"), mark("Shorten it"), mark("Add a section about…")],
  dashboard: [mark("Add a chart of…"), mark("Turn the first chart into a line chart"), mark("Add a KPI with the total"), mark("Add a table with all the data")],
  whiteboard: [mark("Add a note…"), mark("Connect the notes with arrows"), mark("Colour the notes by topic"), mark("Add a title")],
  react: [mark("Add a button…"), mark("Change the colours"), mark("Make it work on a phone"), mark("Fix the error")],
  voice: [mark("Read it more slowly"), mark("Use another voice"), mark("Rewrite the text more simply")],
  page: [mark("Change the colours"), mark("Add a section…"), mark("Make it work on a phone")],
  mermaid: [mark("Add a step…"), mark("Lay it out from left to right"), mark("Explain the diagram")],
  svg: [mark("Change the colours"), mark("Make it simpler"), mark("Add a text…")],
  code: [mark("Explain the code"), mark("Add comments"), mark("Find the bugs")],
  design: [mark("Change the palette"), mark("Add a title…"), mark("Make it more minimal")],
  tracker: [mark("Add an item…"), mark("Mark the first item as done"), mark("Group the items by topic")],
  quiz: [mark("Add a question about…"), mark("Make it harder"), mark("Turn it into flashcards")],
  infographic: [mark("Add a number…"), mark("Change the accent colour"), mark("Add a timeline of…")],
  conceptmap: [mark("Add a branch about…"), mark("Go one level deeper"), mark("Show it as a tree")],
  timeline: [mark("Add an event…"), mark("Group the events by category"), mark("Add the years before")],
  form: [mark("Add a field…"), mark("Add a result…"), mark("Show the results in euro")],
  board: [mark("Add a card…"), mark("Add a column…"), mark("Add due dates to the cards")],
  projectmap: [mark("Map it again"), mark("Leave out the tests"), mark("Explain the main modules")],
  audiosummary: [mark("Make it shorter"), mark("Add a chapter about…"), mark("Read it again")],
  explainer: [mark("Add a step about…"), mark("Make the captions simpler"), mark("Lay it out in a circle")],
};

/** The chips of a kind (the page's when the kind has none of its own), translated. @param {string} kind */
export function suggestionsFor(kind) {
  return (SUGGESTIONS[kind] || SUGGESTIONS.page).map((text) => t(text));
}

/** True when the chip's text is to be finished by the user before sending ("Add a slide about…"). @param {string} text */
export function needsMore(text) {
  return /[…]$|\.\.\.$/.test(String(text || "").trim());
}

/** The text a chip puts in the message box: without its "…", with a space to go on typing. @param {string} text */
export function chipText(text) {
  const value = String(text || "").trim();
  return needsMore(value) ? `${value.replace(/(?:…|\.\.\.)$/, "").trimEnd()} ` : value;
}
