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
    // Sum of the line totals; the discount code is applied once, at checkout
    return this.items.reduce((sum, item) => sum + item.unitCents * item.quantity, 0);
  }
}
