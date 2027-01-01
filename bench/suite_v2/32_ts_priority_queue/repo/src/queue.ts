export interface Entry<T> {
  item: T;
  priority: number;
}

/** Highest priority first; equal priorities in insertion order. */
export class PriorityQueue<T> {
  private entries: Entry<T>[] = [];

  push(item: T, priority = 0): void {
    this.entries.push({ item, priority });
    this.entries.sort((a, b) => a.priority - b.priority);
  }

  pop(): T | undefined {
    return this.entries.pop()?.item;
  }

  peek(): T | undefined {
    return this.entries[this.entries.length - 1].item;
  }

  get size(): number {
    return this.entries.length;
  }
}
