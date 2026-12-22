export function clientKey(req) {
  const headers = req.headers || {};
  if (headers["x-api-key"]) return `key:${headers["x-api-key"]}`;
  const forwarded = headers["x-forwarded-for"];
  if (forwarded) return `ip:${forwarded.split(",")[0].trim()}`;
  return `ip:${req.socket?.remoteAddress ?? "unknown"}`;
}
