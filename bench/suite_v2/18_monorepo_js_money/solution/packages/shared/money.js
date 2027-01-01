// Money helpers shared by the bakery packages. Amounts are integer cents.

const FORMATS = {
  EUR: { thousands: ".", decimal: ",", render: (number) => `${number} €` },
  USD: { thousands: ",", decimal: ".", render: (number) => `$${number}` },
};

export function formatMoney(cents, currency = "EUR") {
  if (!Number.isInteger(cents)) throw new TypeError("cents must be an integer");
  const format = FORMATS[currency];
  if (!format) throw new RangeError(`unsupported currency ${currency}`);
  const absolute = Math.abs(cents);
  const whole = String(Math.floor(absolute / 100)).replace(/\B(?=(\d{3})+(?!\d))/g, format.thousands);
  const decimals = String(absolute % 100).padStart(2, "0");
  return (cents < 0 ? "-" : "") + format.render(`${whole}${format.decimal}${decimals}`);
}

export function sumCents(values) {
  return values.reduce((total, value) => total + value, 0);
}
