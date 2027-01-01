import { formatMoney, sumCents } from "../shared/money.js";

export class Cart {
  constructor() {
    this.items = [];
  }

  add(name, unitCents, quantity = 1) {
    if (quantity < 1) throw new RangeError("quantity must be at least 1");
    this.items.push({ name, unitCents, quantity });
    return this;
  }

  totalCents() {
    return sumCents(this.items.map((item) => item.unitCents * item.quantity));
  }

  lines() {
    return this.items.map((item) => `${item.name} x${item.quantity}: ${formatMoney(item.unitCents * item.quantity)}`);
  }
}
