// Business-day helpers for the order desk.
// All dates are handled in UTC so the results do not depend on the server's time zone.
// Holidays are given as 'YYYY-MM-DD' strings.

export const CUTOFF_HOUR = 14;
const DAY_MS = 24 * 60 * 60 * 1000;

export function startOfDay(date) {
  return new Date(Date.UTC(date.getUTCFullYear(), date.getUTCMonth(), date.getUTCDate()));
}

export function addDays(date, days) {
  return new Date(date.getTime() + days * DAY_MS);
}

export function isoDay(date) {
  return date.toISOString().slice(0, 10);
}

export function isWeekend(date) {
  const day = date.getUTCDay();
  return day === 0 || day === 6;
}

export function isBusinessDay(date, holidays = []) {
  if (isWeekend(date)) return false;
  return !holidays.includes(isoDay(date));
}

export function nextBusinessDay(date, holidays = []) {
  let day = addDays(startOfDay(date), 1);
  while (!isBusinessDay(day, holidays)) {
    day = addDays(day, 1);
  }
  return day;
}

// Move forward `count` business days; the start day itself is never counted.
export function addBusinessDays(date, count, holidays = []) {
  if (!Number.isInteger(count) || count < 0) {
    throw new RangeError(`count must be a non-negative integer, got ${count}`);
  }
  let day = startOfDay(date);
  let added = 0;
  while (added < count) {
    day = addDays(day, 1);
    if (isBusinessDay(day, holidays)) added += 1;
  }
  return day;
}

// Business days after `start` up to and including `end`.
// Negative when `end` comes before `start`.
export function businessDaysBetween(start, end, holidays = []) {
  const from = startOfDay(start);
  const to = startOfDay(end);
  if (to < from) return -businessDaysBetween(end, start, holidays);
  let count = 0;
  for (let day = addDays(from, 1); day <= to; day = addDays(day, 1)) {
    if (isBusinessDay(day, holidays)) count += 1;
  }
  return count;
}

// Day the parcel leaves the warehouse. Orders on a business day before the
// cut-off hour ship the same day; later orders, and orders on weekends or
// holidays, ship the next business day.
export function shipDate(orderTime, { cutoffHour = CUTOFF_HOUR, holidays = [] } = {}) {
  if (!(orderTime instanceof Date) || Number.isNaN(orderTime.getTime())) {
    throw new TypeError('orderTime must be a valid Date');
  }
  const day = startOfDay(orderTime);
  if (!isBusinessDay(day, holidays) || orderTime.getUTCHours() >= cutoffHour) {
    return nextBusinessDay(day, holidays);
  }
  return day;
}

// Earliest and latest delivery day, counted in business days from the ship date.
export function deliveryWindow(orderTime, { minDays = 2, maxDays = 4, holidays = [], cutoffHour } = {}) {
  if (minDays > maxDays) {
    throw new RangeError('minDays cannot be larger than maxDays');
  }
  const shipped = shipDate(orderTime, { cutoffHour, holidays });
  return {
    shipped: isoDay(shipped),
    earliest: isoDay(addBusinessDays(shipped, minDays, holidays)),
    latest: isoDay(addBusinessDays(shipped, maxDays, holidays)),
  };
}
