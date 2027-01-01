import { Emitter } from "./emitter.js";

export class Store {
  constructor(initial = {}) {
    this.state = { ...initial };
    this.events = new Emitter();
  }

  get(key) {
    return this.state[key];
  }

  set(key, value) {
    const previous = this.state[key];
    if (Object.is(previous, value)) return false;
    this.state = { ...this.state, [key]: value };
    this.events.emit("change", { key, value, previous });
    return true;
  }

  subscribe(fn) {
    return this.events.on("change", fn);
  }
}
