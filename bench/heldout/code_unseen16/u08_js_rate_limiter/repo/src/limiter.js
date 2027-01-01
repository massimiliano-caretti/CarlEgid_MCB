import { TokenBucket } from "./bucket.js";
import { systemClock } from "./clock.js";

export class RateLimiter {
  constructor({ capacity = 10, refillPerSec = 1, clock = systemClock } = {}) {
    this.options = { capacity, refillPerSec, clock };
    this.buckets = new Map();
  }

  bucketFor(key) {
    return this.buckets.get(key) || new TokenBucket(this.options);
  }

  allow(key) {
    return this.bucketFor(key).take();
  }

  retryAfterSeconds(key) {
    return Math.ceil(this.bucketFor(key).msUntilToken() / 1000);
  }

  get size() {
    return this.buckets.size;
  }
}
