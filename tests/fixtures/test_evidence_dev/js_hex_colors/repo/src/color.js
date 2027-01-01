// Colour helpers for the theme editor.
// Colours travel as hex strings ("#a1b2c3", "#abc", with or without '#',
// any letter case) and are worked on as { r, g, b } objects with 0-255 channels.

const HEX_RE = /^#?([0-9a-f]{3}|[0-9a-f]{6})$/i;

export function clamp(value, lo = 0, hi = 255) {
  return Math.min(hi, Math.max(lo, value));
}

export function isHex(text) {
  return typeof text === 'string' && HEX_RE.test(text.trim());
}

export function parseHex(text) {
  if (typeof text !== 'string') {
    throw new TypeError('colour must be a string');
  }
  const match = HEX_RE.exec(text.trim());
  if (!match) {
    throw new Error(`invalid hex colour: ${JSON.stringify(text)}`);
  }
  let hex = match[1].toLowerCase();
  if (hex.length === 3) {
    hex = hex.split('').map((c) => c + c).join('');
  }
  return {
    r: parseInt(hex.slice(0, 2), 16),
    g: parseInt(hex.slice(2, 4), 16),
    b: parseInt(hex.slice(4, 6), 16),
  };
}

function channelToHex(value) {
  return clamp(Math.round(value)).toString(16).padStart(2, '0');
}

export function toHex({ r, g, b }) {
  return `#${channelToHex(r)}${channelToHex(g)}${channelToHex(b)}`;
}

function checkPercent(percent) {
  if (!Number.isFinite(percent) || percent < 0 || percent > 100) {
    throw new RangeError(`percent must be between 0 and 100, got ${percent}`);
  }
}

// Move each channel `percent` of the way towards white.
export function lighten(text, percent) {
  checkPercent(percent);
  const { r, g, b } = parseHex(text);
  const up = (c) => c + ((255 - c) * percent) / 100;
  return toHex({ r: up(r), g: up(g), b: up(b) });
}

// Move each channel `percent` of the way towards black.
export function darken(text, percent) {
  checkPercent(percent);
  const { r, g, b } = parseHex(text);
  const down = (c) => c * (1 - percent / 100);
  return toHex({ r: down(r), g: down(g), b: down(b) });
}

// Relative luminance as defined by WCAG 2.x.
export function luminance(text) {
  const { r, g, b } = parseHex(text);
  const lin = (c) => {
    const s = c / 255;
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
}

// Contrast ratio between two colours, from 1 to 21, whatever their order.
export function contrastRatio(a, b) {
  const la = luminance(a);
  const lb = luminance(b);
  const hi = Math.max(la, lb);
  const lo = Math.min(la, lb);
  return (hi + 0.05) / (lo + 0.05);
}

// Black or white text, whichever reads better on the given background.
export function textColorFor(background) {
  return luminance(background) > 0.179 ? '#000000' : '#ffffff';
}
