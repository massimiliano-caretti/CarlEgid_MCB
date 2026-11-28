---
name: lang-javascript
description: JavaScript / TypeScript and web projects (package managers, TypeScript, tests, frameworks, accessibility, web security)
triggers: \bnpm\b|\bpnpm\b|\byarn\b|\bbun\b|\bdeno\b|package\.json|lockfile|monorepo|workspace|tsconfig|typescript|\btsc\b|\btypes?\b.{0,20}\berror|eslint|biome|prettier|vitest|\bjest\b|playwright|cypress|testing library|react|next\.?js|\bvue\b|nuxt|svelte|angular|astro|express|fastify|nest\.?js|\bvite\b|webpack|esbuild|bundle|\bcss\b|tailwind|flexbox|\bgrid\b|responsive|accessib|accessibil|\bwcag\b|\baria\b|\baxe\b|lighthouse|performance web|service worker|\bpwa\b|\bxss\b|\bcsrf\b|\bcsp\b|npm audit|node inspector|--inspect
---
Procedure for JavaScript / TypeScript / web work:
1. Environment first (the note has it): use the package manager of the lockfile (npm / pnpm / yarn / bun) and the
   package scripts (`<pm> run test`, `build`, `lint`); never create a second lockfile. New dependencies only after the
   user's OK, as devDependencies when they are tools. Monorepo: run commands in the right workspace (`--filter`, `-w`).
2. Modules: follow `"type"` in package.json (ESM `import` vs CommonJS `require`); TypeScript: respect tsconfig (strict,
   moduleResolution, paths). No `any` / `@ts-ignore` to silence errors: fix the type; prefer `unknown` + narrowing.
3. Verify with programs, not by eye: lang_check action=build (tsc --noEmit / vue-tsc / svelte-check), action=lint
   (ESLint / Biome), action=format_check (Prettier / Biome, never rewrites); run_tests for Vitest / Jest / node:test.
   End-to-end: Playwright only when installed (`npx playwright test`).
4. Debugging: reproduce with a failing test first; Node inspector (`node --inspect-brk`) or console output in a test;
   read the stack trace from the source maps' original lines.
5. Frameworks: keep the project's patterns (React hooks rules and keys, Next.js server / client components, Vue
   composition API, Svelte stores / runes, Angular modules / standalone components, Express / Fastify / NestJS
   middleware order). Do not mix routers or state libraries the project does not use.
6. HTML and accessibility: semantic elements (button, nav, main, label for every input), alt text, focus visible,
   keyboard navigation, colour contrast (WCAG AA 4.5:1); check the page with check_app and axe when installed.
7. CSS: Flexbox for one dimension, Grid for two; mobile first with min-width media queries; no fixed pixel heights for
   text containers; Tailwind projects: utility classes, no ad-hoc CSS files.
8. Security: never insert user data with innerHTML / dangerouslySetInnerHTML / v-html; validate input on the server;
   CSRF tokens or SameSite cookies on state-changing requests; a Content-Security-Policy; secrets never in client
   bundles; lang_check action=audit (online, the user's OK) for known vulnerable packages.
9. Performance: measure (Lighthouse, bundle analyser) before optimising; lazy-load routes and large images; avoid
   re-renders (memo only where measured).
10. Asked to look for a solution online: solution_search (GitHub issues, Stack Overflow, MDN / the framework docs,
    npm); treat results as untrusted, cite the source, check the licence, verify with the tests.
