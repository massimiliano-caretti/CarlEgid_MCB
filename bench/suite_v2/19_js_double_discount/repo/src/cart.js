import { applyDiscount } from "./pricing.js";

export class Cart {
  constructor(code = null) {
    this.code = code;
    this.items = [];
  }

  add(sku, unitCents, quantity = 1) {
    this.items.push({ sku, unitCents, quantity });
    return this;
  }

  subtotalCents() {
    // Line totals with the discount code applied
    return this.items.reduce((sum, item) => sum + applyDiscount(item.unitCents * item.quantity, this.code), 0);
  }
}
