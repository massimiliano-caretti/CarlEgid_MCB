// Money helpers shared by the bakery packages. Amounts are integer cents.

export function formatMoney(cents) {
  if (!Number.isInteger(cents)) throw new TypeError("cents must be an integer");
  return (cents / 100).toFixed(2);
}

export function sumCents(values) {
  return values.reduce((total, value) => total + value, 0);
}
