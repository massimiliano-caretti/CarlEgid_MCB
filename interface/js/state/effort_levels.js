// @ts-check
/**
 * Answer effort (like the "thinking" levels of ChatGPT and Claude): how much time CarlEgid may spend.
 * Shared by the toolbar selector and the "/effort" command of the composer.
 */

import { mark } from "../i18n/index.js";

export const EFFORT_LEVELS = [
  { value: "auto", label: mark("Auto"), title: mark("Auto: CarlEgid estimates how hard each request is and picks the effort (fast for simple questions, at least normal for code, deep for large changes)") },
  { value: "fast", label: mark("Fast"), title: mark("Fast: quick model, no reasoning, no final checks") },
  { value: "normal", label: mark("Normal"), title: mark("Normal: CarlEgid picks model and depth for each request") },
  { value: "deep", label: mark("Deep"), title: mark("Deep: strongest model, reasoning, more steps and verification (slower)") },
  { value: "heavy", label: mark("Heavy"), title: mark("Heavy: like Deep, then several independent answers compared by a judge (much slower; skipped when it would take too long)") },
];
