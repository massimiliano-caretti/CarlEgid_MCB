# tiny-gateway

A minimal HTTP gateway: routing, API keys and a per-client rate limit.

- `src/bucket.js`: token bucket (`take()`, `msUntilToken()`)
- `src/limiter.js`: one bucket per client key
- `src/middleware.js`: `rateLimit(limiter)`: 429 + Retry-After when a client is over its limit
- `src/keys.js`: the client key of a request (API key, else the first X-Forwarded-For address, else the socket)
- `src/clock.js`: the clock; tests pass a fake one
