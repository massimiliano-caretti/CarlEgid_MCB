import { readFileSync } from "node:fs";
import { createTranslator } from "../../i18n/index.js";

const cache = new Map();

export function translator(locale) {
  if (!cache.has(locale)) {
    const url = new URL(`../locales/${locale}.json`, import.meta.url);
    cache.set(locale, createTranslator(JSON.parse(readFileSync(url, "utf8")), locale));
  }
  return cache.get(locale);
}

export function greeting(name, locale = "it") {
  return translator(locale)("greeting", { name });
}

export function cartSummary(cart, locale = "it") {
  const count = cart.reduce((sum, line) => sum + line.quantity, 0);
  return translator(locale)("cart.items", { count });
}

export function cartTotal(cart, locale = "it") {
  const cents = cart.reduce((sum, line) => sum + line.quantity * line.priceCents, 0);
  const total = new Intl.NumberFormat(locale, { style: "currency", currency: "EUR" }).format(cents / 100);
  return translator(locale)("cart.total", { total });
}

export function unreadBadge(count, locale = "en") {
  return translator(locale)("inbox.unread", { count });
}
