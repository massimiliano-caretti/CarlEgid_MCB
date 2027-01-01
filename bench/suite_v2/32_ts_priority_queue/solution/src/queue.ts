export interface Entry<T> {
  item: T;
  priority: number;
}

interface Slot<T> extends Entry<T> {
  order: number;
}

/** Highest priority first; equal priorities in insertion order. */
export class PriorityQueue<T> {
  private slots: Slot<T>[] = [];
  private counter = 0;

  push(item: T, priority = 0): void {
    this.slots.push({ item, priority, order: this.counter++ });
    this.slots.sort((a, b) => a.priority - b.priority || b.order - a.order);
  }

  pop(): T | undefined {
    return this.slots.pop()?.item;
  }

  peek(): T | undefined {
    return this.slots.length > 0 ? this.slots[this.slots.length - 1].item : undefined;
  }

  get size(): number {
    return this.slots.length;
  }
}
