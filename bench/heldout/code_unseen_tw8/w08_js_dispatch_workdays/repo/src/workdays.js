// The warehouse calendar. Days are "YYYY-MM-DD" strings (UTC), holidays a Set of such strings.
// Working days are Monday to Friday, except holidays. Orders placed at or after CUTOFF_HOUR (UTC) count as placed
// the next day; an order ships on the first working day it counts for.

export const CUTOFF_HOUR = 15;
const DAY_MS = 24 * 60 * 60 * 1000;
const DAY = /^(\d{4})-(\d{2})-(\d{2})$/;

export function parseDay(text) {
  const match = DAY.exec(text);
  if (!match) throw new RangeError(`not a day: ${text}`);
  const [, y, m, d] = match.map(Number);
  const date = new Date(Date.UTC(y, m - 1, d));
  if (date.getUTCMonth() !== m - 1 || date.getUTCDate() !== d) throw new RangeError(`no such day: ${text}`);
  return date;
}

export const formatDay = (date) => date.toISOString().slice(0, 10);

function shift(day, days) {
  return formatDay(new Date(parseDay(day).getTime() + days * DAY_MS));
}

export function isWorkingDay(day, holidays = new Set()) {
  const weekday = parseDay(day).getUTCDay();
  return weekday !== 0 && weekday !== 6 && !holidays.has(day);
}

export function nextWorkingDay(day, holidays = new Set()) {
  let current = day;
  while (!isWorkingDay(current, holidays)) current = shift(current, 1);
  return current;
}

export function addWorkingDays(day, count, holidays = new Set()) {
  if (!Number.isInteger(count)) throw new TypeError("count must be an integer");
  const step = count < 0 ? -1 : 1;
  let current = day;
  for (let left = Math.abs(count); left > 0; ) {
    current = shift(current, step);
    if (isWorkingDay(current, holidays)) left -= 1;
  }
  return current;
}

// Working days after `from` up to and including `to` (negative when `to` is earlier).
export function workingDaysBetween(from, to, holidays = new Set()) {
  if (from > to) return -workingDaysBetween(to, from, holidays);
  let count = 0;
  for (let current = shift(from, 1); current <= to; current = shift(current, 1)) {
    if (isWorkingDay(current, holidays)) count += 1;
  }
  return count;
}

export function shipDay(orderedAt, holidays = new Set()) {
  const placed = new Date(orderedAt);
  if (Number.isNaN(placed.getTime())) throw new RangeError(`not a time: ${orderedAt}`);
  let day = formatDay(placed);
  if (placed.getUTCHours() >= CUTOFF_HOUR) day = shift(day, 1);
  return nextWorkingDay(day, holidays);
}

export function deliveryDay(orderedAt, transitDays, holidays = new Set()) {
  return addWorkingDays(shipDay(orderedAt, holidays), transitDays, holidays);
}
