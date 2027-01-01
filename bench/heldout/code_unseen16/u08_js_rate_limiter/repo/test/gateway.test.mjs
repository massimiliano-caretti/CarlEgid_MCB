import test from "node:test";
import assert from "node:assert/strict";
import { clientKey } from "../src/keys.js";
import { RateLimiter } from "../src/limiter.js";
import { FakeClock } from "../src/clock.js";

test("client keys", () => {
  assert.equal(clientKey({ headers: { "x-api-key": "abc" } }), "key:abc");
  assert.equal(clientKey({ headers: { "x-forwarded-for": "10.0.0.1, 10.0.0.2" } }), "ip:10.0.0.1");
  assert.equal(clientKey({ headers: {}, socket: { remoteAddress: "127.0.0.1" } }), "ip:127.0.0.1");
});

test("a new client is allowed", () => {
  const limiter = new RateLimiter({ capacity: 2, refillPerSec: 1, clock: new FakeClock() });
  assert.equal(limiter.allow("ip:1"), true);
});
