import test from "node:test";
import assert from "node:assert/strict";
import { RateLimiter } from "../src/limiter.js";
import { TokenBucket } from "../src/bucket.js";
import { FakeClock } from "../src/clock.js";
import { rateLimit } from "../src/middleware.js";

function fakeRes() {
  return { statusCode: 200, headers: {}, body: null, setHeader(k, v) { this.headers[k.toLowerCase()] = v; },
           end(b) { this.body = b; } };
}

test("capacity is enforced per client", () => {
  const clock = new FakeClock(1000);
  const limiter = new RateLimiter({ capacity: 3, refillPerSec: 1, clock });
  assert.deepEqual([1, 2, 3, 4].map(() => limiter.allow("a")), [true, true, true, false]);
  assert.equal(limiter.allow("b"), true);
  assert.equal(limiter.allow("a"), false);
  assert.equal(limiter.size, 2);
});

test("frequent callers still get refilled (fractions count)", () => {
  const clock = new FakeClock(0);
  const bucket = new TokenBucket({ capacity: 1, refillPerSec: 1, clock });
  assert.equal(bucket.take(), true);
  const results = [];
  for (let i = 0; i < 8; i++) {
    clock.advance(250);
    results.push(bucket.take());
  }
  assert.deepEqual(results, [false, false, false, true, false, false, false, true]);
});

test("a long pause never gives more than capacity", () => {
  const clock = new FakeClock(0);
  const limiter = new RateLimiter({ capacity: 2, refillPerSec: 5, clock });
  limiter.allow("c"); limiter.allow("c");
  clock.advance(3_600_000);
  assert.deepEqual([1, 2, 3].map(() => limiter.allow("c")), [true, true, false]);
});

test("middleware answers 429 with Retry-After rounded up", () => {
  const clock = new FakeClock(0);
  const limiter = new RateLimiter({ capacity: 1, refillPerSec: 0.4, clock });
  const middleware = rateLimit(limiter);
  const req = { headers: { "x-api-key": "k1" } };
  let passed = 0;
  middleware(req, fakeRes(), () => passed++);
  const res = fakeRes();
  middleware(req, res, () => passed++);
  assert.equal(passed, 1);
  assert.equal(res.statusCode, 429);
  assert.equal(res.headers["retry-after"], "3");
  clock.advance(1000);
  const later = fakeRes();
  middleware(req, later, () => passed++);
  assert.equal(later.headers["retry-after"], "2");
  clock.advance(1500);
  middleware(req, fakeRes(), () => passed++);
  assert.equal(passed, 2);
});
