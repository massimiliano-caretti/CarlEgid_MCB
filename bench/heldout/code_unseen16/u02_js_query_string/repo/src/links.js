import { buildQuery } from "./query.js";
import { slugify } from "./slug.js";

export const BASE = "https://shop.example.com";

export function searchLink(filters = {}) {
  const query = buildQuery(filters);
  return query ? `${BASE}/search?${query}` : `${BASE}/search`;
}

export function productLink(sku, { name, ref } = {}) {
  const path = name ? `${BASE}/p/${sku}/${slugify(name)}` : `${BASE}/p/${sku}`;
  const query = buildQuery({ ref });
  return query ? `${path}?${query}` : path;
}
