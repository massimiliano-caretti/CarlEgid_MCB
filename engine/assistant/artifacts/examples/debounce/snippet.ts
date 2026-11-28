/**
 * debounce: wraps a function so it runs only after the calls stop for `wait` milliseconds.
 * Typical use: a search box that queries the server once the user pauses typing.
 */
export function debounce<A extends unknown[]>(fn: (...args: A) => void, wait = 250) {
  let timer: ReturnType<typeof setTimeout> | undefined;

  const debounced = (...args: A): void => {
    if (timer !== undefined) clearTimeout(timer);
    timer = setTimeout(() => {
      timer = undefined;
      fn(...args);
    }, wait);
  };

  /** Drops a pending call, e.g. when the component goes away. */
  debounced.cancel = (): void => {
    if (timer !== undefined) clearTimeout(timer);
    timer = undefined;
  };

  return debounced;
}

// Example
const search = debounce((text: string) => console.log("searching for", text), 300);
search("g");
search("ga");
search("gar");            // only this one runs, 300 ms after the last keystroke
