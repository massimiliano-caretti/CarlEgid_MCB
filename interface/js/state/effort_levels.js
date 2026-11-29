// @ts-check
/**
 * Answer effort (like the "thinking" levels of ChatGPT and Claude): how much time CarlEgid may spend.
 * Shared by the toolbar selector and the "/effort" command of the composer.
 */

import { mark } from "../i18n/index.js";

// Shown with Claude's names (the owner, 2026-11-28): Low, Medium, High, Max; the values stay CarlEgid's (the engine
// also accepts low / medium / high / xhigh / max: engine/agents/strategy/effort_names.py)
export const EFFORT_LEVELS = [
  { value: "auto", label: mark("Auto"), title: mark("Auto: CarlEgid estimates how hard each request is and picks the effort (low for simple questions, at least medium for code, high for large changes)") },
  { value: "fast", label: mark("Low"), title: mark("Low: quick model, no reasoning, no final checks") },
  { value: "normal", label: mark("Medium"), title: mark("Medium: CarlEgid picks model and depth for each request") },
  { value: "deep", label: mark("High"), title: mark("High: strongest model, reasoning, more steps and verification (slower)") },
  { value: "heavy", label: mark("Max"), title: mark("Max: like High, then several independent answers compared by a judge (much slower; skipped when it would take too long)") },
];
