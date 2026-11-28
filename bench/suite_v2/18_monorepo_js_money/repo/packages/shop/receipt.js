import { formatMoney } from "../shared/money.js";

export function renderReceipt(cart, { title = "Forno Bianchi" } = {}) {
  return [title, ...cart.lines(), `Totale: ${formatMoney(cart.totalCents())}`].join("\n");
}
