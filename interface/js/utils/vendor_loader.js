/**
 * On-demand loading of the large vendor libraries (highlight.js, KaTeX, Chart.js).
 *
 * They are no longer loaded by index.html before the interface starts: the first code block,
 * formula or chart asks for its library, and what was drawn in the meantime is upgraded in place
 * when it arrives (code coloured, formulas typeset). The URLs come from the "vendor-manifest"
 * block of index.html, which the interface server rewrites with versioned (long-cached) URLs.
 */

const FALLBACK_URLS = {
  hljs: { script: "vendor/highlight.min.js" },
  katex: { script: "vendor/katex/katex.min.js", style: "vendor/katex/katex.min.css" },
  chart: { script: "vendor/chart.umd.min.js" },
};
const GLOBALS = { hljs: "hljs", katex: "katex", chart: "Chart" };
const PENDING_CODE = "hlPending";          // data-hl-pending on <code> waiting for highlight.js
const PENDING_MATH = "mathPending";        // data-math-pending on <span> waiting for KaTeX
const LATER_CODE = "hlLater";              // data-hl-later on <code> of an older turn, coloured near the view

const loading = new Map();
let manifest = null;

function urlsFor(name) {
  if (!manifest) {
    try {
      manifest = JSON.parse(document.getElementById("vendor-manifest")?.textContent || "{}");
    } catch (_) {
      manifest = {};
    }
  }
  return { ...FALLBACK_URLS[name], ...(manifest[name] || {}) };
}

export function isVendorLoaded(name) {
  return Boolean(window[GLOBALS[name]]);
}

/** Loads a library once; resolves when its global object is available (rejects if the file cannot be loaded). */
export function loadVendor(name) {
  if (isVendorLoaded(name)) return Promise.resolve(window[GLOBALS[name]]);
  if (loading.has(name)) return loading.get(name);
  const { script, style } = urlsFor(name);
  if (style && !document.querySelector(`link[data-vendor="${name}"]`)) {
    const link = document.createElement("link");
    link.rel = "stylesheet";
    link.href = style;
    link.dataset.vendor = name;
    document.head.append(link);
  }
  const promise = new Promise((resolve, reject) => {
    const tag = document.createElement("script");
    tag.src = script;
    tag.async = true;
    tag.onload = () => (isVendorLoaded(name) ? resolve(window[GLOBALS[name]]) : reject(new Error(`${name} not available`)));
    tag.onerror = () => { loading.delete(name); reject(new Error(`${name} could not be loaded`)); };
    document.head.append(tag);
  });
  loading.set(name, promise);
  promise.then(() => upgradePending(name), () => { /* the content stays readable without the library */ });
  return promise;
}

// ---------------------------------------------------------------------------
// Code highlighting
// ---------------------------------------------------------------------------

function highlightNow(codeElement, language) {
  try {
    if (language && window.hljs.getLanguage(language)) {
      codeElement.innerHTML = window.hljs.highlight(codeElement.textContent, { language }).value;
    } else {
      window.hljs.highlightElement(codeElement);
    }
  } catch (_) { /* leave the code without colours */ }
}

/**
 * Colours a <code> element now, or as soon as highlight.js has been loaded; with later(element, work), when that
 * says (the text is the same before and after: only the colours wait; data-hl-later marks the block meanwhile).
 */
export function highlightCode(codeElement, language = "", later = null) {
  if (later) {
    codeElement.dataset[LATER_CODE] = language || "";
    later(codeElement, () => {
      delete codeElement.dataset[LATER_CODE];
      highlightCode(codeElement, language);
    });
    return;
  }
  if (window.hljs) {
    highlightNow(codeElement, language);
    return;
  }
  codeElement.dataset[PENDING_CODE] = language || "";
  loadVendor("hljs").catch(() => {});
}

// ---------------------------------------------------------------------------
// Formulas
// ---------------------------------------------------------------------------

function typesetNow(span, source, display) {
  try {
    // trust:false (default): KaTeX does not allow arbitrary HTML inside the formulas
    span.innerHTML = window.katex.renderToString(source, { displayMode: display, throwOnError: false });
  } catch (_) {
    span.textContent = source;
  }
}

/** Fills a <span> with a formula now, or shows its source until KaTeX has been loaded. */
export function typesetFormula(span, source, display) {
  if (window.katex) {
    typesetNow(span, source, display);
    return;
  }
  span.textContent = source;
  span.dataset[PENDING_MATH] = display ? "display" : "inline";
  span.dataset.mathSource = source;
  loadVendor("katex").catch(() => {});
}

/** Upgrades what was drawn while the library was loading. */
function upgradePending(name) {
  if (name === "hljs") {
    document.querySelectorAll("code[data-hl-pending]").forEach((code) => {
      const language = code.dataset[PENDING_CODE];
      delete code.dataset[PENDING_CODE];
      highlightNow(code, language);
    });
  } else if (name === "katex") {
    document.querySelectorAll("span[data-math-pending]").forEach((span) => {
      const display = span.dataset[PENDING_MATH] === "display";
      const source = span.dataset.mathSource || span.textContent;
      delete span.dataset[PENDING_MATH];
      delete span.dataset.mathSource;
      typesetNow(span, source, display);
    });
  }
}
