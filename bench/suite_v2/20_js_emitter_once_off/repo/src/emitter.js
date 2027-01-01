export class Emitter {
  constructor() {
    this.listeners = new Map();
  }

  on(event, fn) {
    if (typeof fn !== "function") throw new TypeError("listener must be a function");
    if (!this.listeners.has(event)) this.listeners.set(event, []);
    this.listeners.get(event).push(fn);
  }

  emit(event, ...args) {
    const list = this.listeners.get(event) ?? [];
    for (const fn of list) fn(...args);
    return list.length > 0;
  }

  listenerCount(event) {
    return (this.listeners.get(event) ?? []).length;
  }
}
