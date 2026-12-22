# shop-links

Builds the links of the shop's search and product pages.

- `src/query.js`: `buildQuery(params)` / `parseQuery(text)`; arrays repeat the key (`tag=a&tag=b`).
- `src/links.js`: `searchLink(filters)`, `productLink(sku, options)`.
- `src/slug.js`: product slugs.

`npm test` (or `node --test`) runs the tests.
