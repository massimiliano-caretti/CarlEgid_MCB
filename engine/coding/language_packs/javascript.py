"""
The JavaScript / TypeScript + web language pack: projects whose code is mostly JS / TS / HTML / CSS (a package.json,
deno.json or tsconfig.json at the root, or a static site). The note says the package manager (from the lockfile),
workspaces, module type, TypeScript strictness, frameworks, bundlers, test runners and the package scripts; the pack's
tools lint (ESLint / Biome), check the formatting (Prettier / Biome), type-check (tsc, vue-tsc, svelte-check) and audit
(npm / pnpm / yarn, online with the user's OK). Web pages are checked with the existing check_app (headless browser).
"""

from __future__ import annotations

from pathlib import Path

from engine.coding.language_packs import SearchSpec
from engine.coding.language_packs.pack_kit import joined, make_pack, read_json, read_text

LOCKFILES = (("pnpm-lock.yaml", "pnpm"), ("yarn.lock", "yarn"), ("bun.lock", "bun"), ("bun.lockb", "bun"),
             ("package-lock.json", "npm"), ("deno.lock", "deno"))
FRAMEWORKS = (("next", "Next.js"), ("nuxt", "Nuxt"), ("@sveltejs/kit", "SvelteKit"), ("svelte", "Svelte"),
              ("@angular/core", "Angular"), ("astro", "Astro"), ("@remix-run/react", "Remix"), ("react", "React"),
              ("vue", "Vue"), ("solid-js", "Solid"), ("@nestjs/core", "NestJS"), ("express", "Express"),
              ("fastify", "Fastify"), ("hono", "Hono"), ("electron", "Electron"), ("react-native", "React Native"),
              ("tailwindcss", "Tailwind CSS"), ("@prisma/client", "Prisma"), ("typeorm", "TypeORM"),
              ("drizzle-orm", "Drizzle"), ("knex", "Knex"))
BUNDLERS = (("vite", "Vite"), ("webpack", "webpack"), ("esbuild", "esbuild"), ("rollup", "Rollup"),
            ("parcel", "Parcel"), ("turbo", "Turborepo"), ("nx", "Nx"))
TESTS = (("vitest", "Vitest"), ("jest", "Jest"), ("mocha", "Mocha"), ("@playwright/test", "Playwright"),
         ("cypress", "Cypress"), ("@testing-library/react", "Testing Library"), ("@testing-library/vue", "Testing Library"),
         ("ava", "AVA"))
QUALITY = (("eslint", "ESLint"), ("@biomejs/biome", "Biome"), ("prettier", "Prettier"), ("typescript", "TypeScript"),
           ("husky", "husky"), ("lint-staged", "lint-staged"))


def package_manager(root: Path) -> str:
    for name, manager in LOCKFILES:
        if (root / name).exists():
            return manager
    if (root / "deno.json").exists() or (root / "deno.jsonc").exists():
        return "deno"
    manager = str(read_json(root / "package.json").get("packageManager") or "")
    return manager.split("@")[0] if manager else ("npm" if (root / "package.json").exists() else "")


def facts(root: Path) -> list[str]:
    data = read_json(root / "package.json")
    deps = {**(data.get("dependencies") or {}), **(data.get("devDependencies") or {})}
    manager = package_manager(root)
    found = []
    if data:
        name = f"{data.get('name') or root.name} {data.get('version') or ''}".strip()
        parts = [f"package {name}"]
        if manager:
            locks = [lock for lock, _ in LOCKFILES if (root / lock).exists()]
            parts.append(f"package manager {manager}" + (f" ({joined(locks)})" if locks else " (no lockfile)"))
            if len({tool for lock, tool in LOCKFILES if (root / lock).exists()}) > 1:
                parts.append("SEVERAL lockfiles: keep only the one of the package manager in use")
        if data.get("workspaces") or (root / "pnpm-workspace.yaml").exists():
            parts.append("monorepo (workspaces)")
        parts.append(f"modules {'ESM' if data.get('type') == 'module' else 'CommonJS (no type: module)'}")
        engines = (data.get("engines") or {}).get("node") if isinstance(data.get("engines"), dict) else None
        if engines:
            parts.append(f"node {engines}")
        found.append("; ".join(parts) + ".")
    elif manager == "deno":
        found.append("Deno project (deno.json).")
    else:
        pages = len(list(root.glob("*.htm*")))
        found.append(f"Static web pages ({pages} HTML at the root, no package.json): plain HTML / CSS / JS.")
    tsconfig = root / "tsconfig.json"
    if tsconfig.exists():
        options = read_json(tsconfig).get("compilerOptions") or {}
        strict = options.get("strict")
        text = read_text(tsconfig)
        found.append("TypeScript: " + ("strict mode" if strict is True else "NOT strict (strict is off: new code "
                                                                              "still fully typed, no `any`)")
                     + (f", target {options.get('target')}" if options.get("target") else "")
                     + (", extends a shared config" if '"extends"' in text else "") + ".")
    kinds = [(label, [name for key, name in group if key in deps]) for label, group in
             (("frameworks", FRAMEWORKS), ("bundlers", BUNDLERS), ("tests", TESTS), ("quality", QUALITY))]
    stack = [f"{label}: {joined(dict.fromkeys(names))}" for label, names in kinds if names]
    if stack:
        found.append("; ".join(stack) + ".")
    scripts = data.get("scripts") or {}
    if isinstance(scripts, dict) and scripts:
        runner = {"npm": "npm run", "pnpm": "pnpm", "yarn": "yarn", "bun": "bun run"}.get(manager, "npm run")
        found.append(f"scripts ({runner} <name>): {joined(scripts, 10)}.")
    return found


RULES = (
    "Use the project's package manager and its scripts (never mix lockfiles); new packages only with the user's OK. "
    "Match the module system (ESM / CommonJS) and the TypeScript settings; no `any` to silence the type checker.",
    "Web pages: semantic HTML and accessibility (labels, alt, contrast, keyboard; axe when installed), responsive CSS, "
    "no innerHTML with user data (XSS), CSP / CSRF on servers; check the page with check_app (headless browser).",
)

SEARCH = SearchSpec("javascript", "javascript", ("developer.mozilla.org", "nodejs.org", "typescriptlang.org"), "npm")

PACK = make_pack("javascript", "JavaScript / TypeScript", facts, RULES, search=SEARCH)
