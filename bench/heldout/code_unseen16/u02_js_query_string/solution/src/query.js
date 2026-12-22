// Query strings of the shop's links.

export function buildQuery(params) {
  const parts = [];
  for (const [key, value] of Object.entries(params)) {
    if (value === null || value === undefined) continue;
    const values = Array.isArray(value) ? value : [value];
    for (const item of values) {
      parts.push(`${encodeURIComponent(key)}=${encodeURIComponent(String(item))}`);
    }
  }
  return parts.join("&");
}

export function parseQuery(text) {
  const result = {};
  const body = text.startsWith("?") ? text.slice(1) : text;
  if (!body) return result;
  for (const pair of body.split("&")) {
    const index = pair.indexOf("=");
    const key = decodeURIComponent(index < 0 ? pair : pair.slice(0, index));
    const value = index < 0 ? "" : decodeURIComponent(pair.slice(index + 1));
    if (key in result) {
      result[key] = [].concat(result[key], value);
    } else {
      result[key] = value;
    }
  }
  return result;
}
