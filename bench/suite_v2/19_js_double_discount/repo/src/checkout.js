import { applyDiscount, discountFor, shippingFor } from "./pricing.js";

export function checkoutTotal(cart) {
  const subtotal = cart.subtotalCents();
  const discounted = applyDiscount(subtotal, cart.code);
  const shipping = shippingFor(subtotal, cart.code);
  return { subtotal, discount: discountFor(subtotal, cart.code), shipping, total: discounted + shipping };
}
