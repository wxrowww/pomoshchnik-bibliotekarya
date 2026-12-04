#!/usr/bin/env bash
# Сборка AppImage для Linux. Запускать на Linux после build_backend.sh.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
root="$(cd "$here/.." && pwd)"
version="$(node -p "require('$here/electron/package.json').version")"
stage="$here/build/release/Pomoshchnik-bibliotekarya-$version-$(date +%Y%m%d-%H%M%S)"
backend="$here/build/backend/FSEMBackend/FSEMBackend"
electron_dist="$here/electron/node_modules/electron/dist"

if [ ! -x "$backend" ]; then echo "Нет backend: $backend (сначала build_backend.sh)" >&2; exit 1; fi
if [ ! -x "$electron_dist/electron" ]; then echo "Нет Electron для Linux: выполните npm ci на Linux" >&2; exit 1; fi
mkdir -p "$stage"
cp -a "$electron_dist/." "$stage/"
mkdir -p "$stage/resources/app" "$stage/desktop_app/backend_bin" \
         "$stage/data/logo/themes" "$stage/fsem_files"
for name in main.cjs preload.cjs site-preload.cjs shell.html settings.html package.json package-lock.json; do
  cp "$here/electron/$name" "$stage/resources/app/$name"
done
(cd "$stage/resources/app" && npm ci --omit=dev --ignore-scripts --no-audit --no-fund && node -e "require.resolve('electron-updater')")
cp -a "$here/build/backend/FSEMBackend/." "$stage/desktop_app/backend_bin/"
cp "$root"/data/logo/themes/*.png "$stage/data/logo/themes/"
cp "$root/fsem_files/exportfsm.docx" "$stage/fsem_files/"
cp -R "$root/legal" "$stage/legal"

out="$root/data/releases/desktop"
mkdir -p "$out"
cd "$here/electron"
./node_modules/.bin/electron-builder --linux AppImage --prepackaged "$stage" --config builder.json
if [ ! -f "$out/Pomoshchnik-bibliotekarya-$version.AppImage" ]; then
  echo "AppImage не создан" >&2
  exit 1
fi
echo "APPIMAGE: $out/Pomoshchnik-bibliotekarya-$version.AppImage"
