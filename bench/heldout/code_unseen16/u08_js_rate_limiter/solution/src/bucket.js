import { systemClock } from "./clock.js";

export class TokenBucket {
  constructor({ capacity, refillPerSec, clock = systemClock }) {
    if (!(capacity >= 1)) throw new RangeError("capacity must be at least 1");
    if (!(refillPerSec > 0)) throw new RangeError("refillPerSec must be positive");
    this.capacity = capacity;
    this.refillPerSec = refillPerSec;
    this.clock = clock;
    this.tokens = capacity;
    this.last = clock.now();
  }

  refill() {
    const now = this.clock.now();
    const elapsedSec = Math.max(0, now - this.last) / 1000;
    this.tokens = Math.min(this.capacity, this.tokens + elapsedSec * this.refillPerSec);
    this.last = now;
  }

  take() {
    this.refill();
    if (this.tokens >= 1) {
      this.tokens -= 1;
      return true;
    }
    return false;
  }

  msUntilToken() {
    this.refill();
    if (this.tokens >= 1) return 0;
    return ((1 - this.tokens) / this.refillPerSec) * 1000;
  }
}
