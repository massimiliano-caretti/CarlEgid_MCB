export class Emitter {
  constructor() {
    this.listeners = new Map();
  }

  on(event, fn) {
    return this.#add(event, fn, fn);
  }

  once(event, fn) {
    const wrapper = (...args) => {
      this.#remove(event, wrapper);
      fn(...args);
    };
    return this.#add(event, wrapper, fn);
  }

  off(event, fn) {
    const list = this.listeners.get(event);
    if (!list) return;
    const index = list.findIndex((entry) => entry.original === fn);
    if (index >= 0) list.splice(index, 1);
  }

  emit(event, ...args) {
    const list = [...(this.listeners.get(event) ?? [])];
    for (const entry of list) entry.call(...args);     // a snapshot: changes during the emit apply to the next one
    return list.length > 0;
  }

  listenerCount(event) {
    return (this.listeners.get(event) ?? []).length;
  }

  #add(event, call, original) {
    if (typeof original !== "function") throw new TypeError("listener must be a function");
    if (!this.listeners.has(event)) this.listeners.set(event, []);
    const entry = { call, original };
    this.listeners.get(event).push(entry);
    return () => this.#remove(event, call);
  }

  #remove(event, call) {
    const list = this.listeners.get(event);
    if (!list) return;
    const index = list.findIndex((entry) => entry.call === call);
    if (index >= 0) list.splice(index, 1);
  }
}
