// Discount codes. Amounts are integer cents.

export const CODES = {
  SAVE10: { percent: 10 },
  SAVE20: { percent: 20, minimumCents: 10000 },
  FREESHIP: { freeShipping: true },
};

export const SHIPPING_CENTS = 590;
export const FREE_SHIPPING_FROM_CENTS = 6000;

export function discountFor(subtotalCents, code) {
  const rule = code ? CODES[code] : undefined;
  if (code && !rule) throw new Error(`unknown code ${code}`);
  if (!rule || !rule.percent) return 0;
  if (rule.minimumCents && subtotalCents < rule.minimumCents) return 0;
  return Math.round((subtotalCents * rule.percent) / 100);
}

export function applyDiscount(subtotalCents, code) {
  return subtotalCents - discountFor(subtotalCents, code);
}

export function shippingFor(subtotalCents, code) {
  if (code && CODES[code]?.freeShipping) return 0;
  return subtotalCents >= FREE_SHIPPING_FROM_CENTS ? 0 : SHIPPING_CENTS;
}
