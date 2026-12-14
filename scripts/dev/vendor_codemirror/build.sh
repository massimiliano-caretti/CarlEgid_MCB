#!/usr/bin/env bash
# Builds kinds/vendor/codemirror-<version>.min.js for the notebook kind (docs/ARTIFACTS.md §5 "notebook",
# kinds/vendor/VENDOR.md). Run it in an EMPTY folder outside the repository:
#     scripts/dev/vendor_codemirror/build.sh <empty folder>
# It copies package.json, package-lock.json, entry.js and rollup.config.mjs there, installs exactly the locked tree
# (npm ci --ignore-scripts: no package runs anything), builds twice and checks the two outputs are the same bytes,
# then prints the sha256 to compare with VENDOR.md. Node 22.22.1 and npm 9.2.0 made the vendored file.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
work="${1:?an empty folder to build in}"
mkdir -p "$work"
[ -z "$(ls -A "$work")" ] || { echo "$work is not empty" >&2; exit 1; }
cp "$here/package.json" "$here/package-lock.json" "$here/entry.js" "$here/rollup.config.mjs" "$work/"
cd "$work"
echo "node $(node --version), npm $(npm --version)"
npm ci --ignore-scripts --no-audit --no-fund
npx --no-install rollup -c rollup.config.mjs
first="$(sha256sum dist/codemirror.min.js | cut -d' ' -f1)"
rm -rf dist
npx --no-install rollup -c rollup.config.mjs
second="$(sha256sum dist/codemirror.min.js | cut -d' ' -f1)"
[ "$first" = "$second" ] || { echo "two builds differ: $first $second" >&2; exit 1; }
echo "$(wc -c < dist/codemirror.min.js) bytes, sha256 $first"
