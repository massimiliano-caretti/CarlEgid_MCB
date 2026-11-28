/** Human-readable durations: 3_723_000 ms -> "1h 2m 3s" (zero parts are left out). */
export function formatDuration(ms: number): string {
  if (!Number.isFinite(ms) || ms < 0) {
    throw new RangeError(`invalid duration: ${ms}`);
  }
  const totalSeconds = Math.floor(ms / 1000);
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const seconds = totalSeconds % 60;
  const parts: string[] = [];
  if (hours > 0) parts.push(`${hours}h`);
  if (minutes > 0) parts.push(`${minutes}m`);
  if (seconds > 0 || parts.length === 0) parts.push(`${seconds}s`);
  return parts.join(" ");
}

/** Parses "1h 2m 3s" (any subset of the parts) back into milliseconds. */
export function parseDuration(text: string): number {
  let total = 0;
  let matched = false;
  for (const match of text.matchAll(/(\d+)\s*([hms])/g)) {
    matched = true;
    const value = Number(match[1]);
    const unit = match[2];
    total += unit === "h" ? value * 3600 : unit === "m" ? value * 60 : value;
  }
  if (!matched) {
    throw new SyntaxError(`not a duration: ${text}`);
  }
  return total * 1000;
}
