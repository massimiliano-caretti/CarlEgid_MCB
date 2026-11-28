import { PriorityQueue } from "./queue.js";

export interface Task {
  name: string;
  priority?: number;
}

function queueOf(tasks: Task[]): PriorityQueue<Task> {
  const queue = new PriorityQueue<Task>();
  for (const task of tasks) {
    queue.push(task, task.priority ?? 0);
  }
  return queue;
}

/** Names of the tasks in the order they run: urgent first, then in submission order. */
export function runOrder(tasks: Task[]): string[] {
  const queue = queueOf(tasks);
  const order: string[] = [];
  while (queue.size > 0) {
    const next = queue.pop();
    if (next) order.push(next.name);
  }
  return order;
}

/** The task that would run next, or undefined when there is none. */
export function nextTask(tasks: Task[]): string | undefined {
  return queueOf(tasks).peek()?.name;
}
