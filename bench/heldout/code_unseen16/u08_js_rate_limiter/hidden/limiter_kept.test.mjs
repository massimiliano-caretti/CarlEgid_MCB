import test from "node:test";
import assert from "node:assert/strict";
import { TokenBucket } from "../src/bucket.js";
import { FakeClock } from "../src/clock.js";
import { clientKey } from "../src/keys.js";
import { rateLimit } from "../src/middleware.js";
import { RateLimiter } from "../src/limiter.js";
import { router } from "../src/routes.js";

test("bucket arguments are checked", () => {
  assert.throws(() => new TokenBucket({ capacity: 0, refillPerSec: 1 }), RangeError);
  assert.throws(() => new TokenBucket({ capacity: 2, refillPerSec: 0 }), RangeError);
});

test("a full bucket needs no wait", () => {
  const bucket = new TokenBucket({ capacity: 2, refillPerSec: 1, clock: new FakeClock(5) });
  assert.equal(bucket.msUntilToken(), 0);
  assert.equal(bucket.take(), true);
});

test("middleware lets allowed requests through untouched", () => {
  const limiter = new RateLimiter({ capacity: 5, refillPerSec: 1, clock: new FakeClock() });
  const res = { statusCode: 200, setHeader() { throw new Error("no header expected"); }, end() {} };
  let called = false;
  rateLimit(limiter)({ headers: { "x-forwarded-for": "1.2.3.4" } }, res, () => { called = true; });
  assert.equal(called, true);
  assert.equal(res.statusCode, 200);
});

test("keys and routes", () => {
  assert.equal(clientKey({}), "ip:unknown");
  const res = { statusCode: 200, end(b) { this.body = b; } };
  router({ "GET /a": (req, r) => r.end("A") })({ method: "GET", url: "/b?x=1" }, res);
  assert.equal(res.statusCode, 404);
});
