import { clientKey } from "./keys.js";

export function rateLimit(limiter, keyOf = clientKey) {
  return function rateLimitMiddleware(req, res, next) {
    const key = keyOf(req);
    if (limiter.allow(key)) return next();
    res.statusCode = 429;
    res.setHeader("Retry-After", String(limiter.retryAfterSeconds(key)));
    res.end("Too Many Requests");
  };
}
