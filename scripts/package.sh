#!/usr/bin/env bash
# Builds out/legion-auto-settings.zip, in the layout Decky installs.
set -euo pipefail
cd "$(dirname "$0")/.."
pnpm run build
rm -rf out && mkdir -p out/legion-auto-settings/dist
cp -r plugin.json package.json main.py LICENSE README.md THIRD_PARTY_NOTICES.md py_modules out/legion-auto-settings/
cp dist/index.js out/legion-auto-settings/dist/
find out \( -name __pycache__ -o -name .pytest_cache \) -prune -exec rm -rf {} +
(cd out && zip -qr legion-auto-settings.zip legion-auto-settings)
