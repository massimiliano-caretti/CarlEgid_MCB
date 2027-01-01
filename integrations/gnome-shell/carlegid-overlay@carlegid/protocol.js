// CarlEgid overlay (DESK-D1): the checks of what CarlEgid sends to the extension, one JSON object per line.
// Plain functions with no GNOME import, so the tests run them with node (tests/unit/tools/desktop/test_overlay_gnome.py).
//
// In:  {"op": "hello", "seq"}                       -> {"ready": 1, "proto", "uuid", "version"}
//      {"op": "draw", "seq", "items": [...], "bar"} -> {"ack": seq, "op": "draw"}
//      {"op": "hide" | "show" | "ping", "seq"}      -> {"ack": seq, "op"} (hide: after the next frame without the ink)
//      {"op": "quit"}                                -> the connection closed, the ink cleared
// Out: {"event": "clear" | "stop", "name"}           (the owner pressed a button of the bar)
// Anything else (bad JSON, an unknown op, a line too long) ends the connection: the ink is cleared, nothing is guessed.

export const PROTO = 1;
export const MAX_LINE = 262144;
export const MAX_ITEMS = 24;
export const KINDS = ['pointer', 'arrow', 'box', 'circle', 'highlight', 'note'];
const OPS = ['hello', 'draw', 'hide', 'show', 'ping', 'quit'];
const LIMIT = 20000;          // logical pixels: no item is drawn absurdly far or large
const MAX_TEXT = 200;
const MAX_BAR_LINES = 6;

function number(value, fallback = 0) {
    return typeof value === 'number' && Number.isFinite(value) ? Math.max(-LIMIT, Math.min(LIMIT, value)) : fallback;
}

function words(value) {
    // eslint-disable-next-line no-control-regex
    return typeof value === 'string' ? value.replace(/[\u0000-\u001f\u007f]/g, ' ').slice(0, MAX_TEXT) : '';
}

export function cleanItems(items) {
    if (!Array.isArray(items))
        return [];
    const clean = [];
    for (const item of items.slice(-MAX_ITEMS)) {
        if (!item || typeof item !== 'object' || !KINDS.includes(item.kind))
            continue;
        clean.push({
            kind: item.kind, x: number(item.x), y: number(item.y), x2: number(item.x2), y2: number(item.y2),
            w: Math.max(0, number(item.w)), h: Math.max(0, number(item.h)),
            r: Math.max(0, Math.min(2000, number(item.r, 26))), label: words(item.label), text: words(item.text),
        });
    }
    return clean;
}

export function cleanBar(bar) {
    const empty = {show: false, lines: [], labels: {clear: 'Clear', stop: 'Stop'}};
    if (!bar || typeof bar !== 'object' || Array.isArray(bar))
        return empty;
    const lines = Array.isArray(bar.lines) ? bar.lines.slice(0, MAX_BAR_LINES).map(words).filter(Boolean) : [];
    const labels = bar.labels && typeof bar.labels === 'object' ? bar.labels : {};
    return {
        show: bar.show === true && lines.length > 0, lines,
        labels: {clear: words(labels.clear) || empty.labels.clear, stop: words(labels.stop) || empty.labels.stop},
    };
}

export function parse(line) {
    if (typeof line !== 'string' || line.length > MAX_LINE)
        return null;
    let message;
    try {
        message = JSON.parse(line);
    } catch {
        return null;
    }
    if (!message || typeof message !== 'object' || Array.isArray(message) || !OPS.includes(message.op))
        return null;
    const seq = Number.isInteger(message.seq) && message.seq >= 0 ? message.seq : 0;
    if (message.op !== 'draw')
        return {op: message.op, seq};
    return {op: 'draw', seq, items: cleanItems(message.items), bar: cleanBar(message.bar)};
}

export function line(object) {
    return `${JSON.stringify(object)}\n`;
}
