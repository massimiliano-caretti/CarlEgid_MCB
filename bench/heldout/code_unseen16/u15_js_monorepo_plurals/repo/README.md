# shop-monorepo

- `packages/i18n`: `createTranslator(messages, locale)` returns `t(key, vars)`.
- `packages/app`: the shop's UI texts (`locales/it.json`, `locales/en.json`) and the functions that build them.

`node --test` from this folder runs every package's tests.
