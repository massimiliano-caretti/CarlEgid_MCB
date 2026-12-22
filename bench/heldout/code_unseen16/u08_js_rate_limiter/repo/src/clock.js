export const systemClock = { now: () => Date.now() };

export class FakeClock {
  constructor(start = 0) {
    this.time = start;
  }
  now() {
    return this.time;
  }
  advance(ms) {
    this.time += ms;
  }
}
