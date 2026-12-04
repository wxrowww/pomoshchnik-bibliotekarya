#!/usr/bin/env bash
# Подготовить нативный Electron.app для macOS после build_backend.sh.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
root="$(cd "$here/.." && pwd)"
version="$(node -p "require('$here/electron/package.json').version")"
backend="$here/build/backend/FSEMBackend/FSEMBackend"
electron_app="$here/electron/node_modules/electron/dist/Electron.app"
stage="$here/build/release/Pomoshchnik-bibliotekarya-$version-$(date +%Y%m%d-%H%M%S).app"

[ -x "$backend" ] || { echo "Сначала запустите build_backend.sh" >&2; exit 1; }
[ -d "$electron_app" ] || { echo "Установите Electron: cd desktop_app/electron && npm ci" >&2; exit 1; }
mkdir -p "$(dirname "$stage")"
cp -a "$electron_app" "$stage"
resources="$stage/Contents/Resources"
mkdir -p "$resources/app" "$resources/desktop_app/backend_bin" \
  "$resources/data/logo/themes" "$resources/fsem_files"
for name in main.cjs preload.cjs site-preload.cjs shell.html settings.html package.json package-lock.json; do
  cp "$here/electron/$name" "$resources/app/$name"
done
(cd "$resources/app" && npm ci --omit=dev --ignore-scripts --no-audit --no-fund && node -e "require.resolve('electron-updater')")
cp -a "$here/build/backend/FSEMBackend/." "$resources/desktop_app/backend_bin/"
cp "$root"/data/logo/themes/*.png "$resources/data/logo/themes/"
cp "$root/fsem_files/exportfsm.docx" "$resources/fsem_files/"
cp -R "$root/legal" "$resources/legal"

python3 "$here/build_icon.py"
cp "$here/electron/app.png" "$resources/app.png"
iconset="$here/build/app.iconset"
mkdir -p "$iconset"
for size in 16 32 128 256 512; do
  sips -z "$size" "$size" "$here/electron/app.png" --out "$iconset/icon_${size}x${size}.png" >/dev/null
  twice=$((size * 2))
  sips -z "$twice" "$twice" "$here/electron/app.png" --out "$iconset/icon_${size}x${size}@2x.png" >/dev/null
done
iconutil -c icns "$iconset" -o "$resources/app.icns"
plutil -replace CFBundleIconFile -string 'app.icns' "$stage/Contents/Info.plist"
plutil -replace CFBundleName -string 'Помощник библиотекаря' "$stage/Contents/Info.plist"
plutil -replace CFBundleDisplayName -string 'Помощник библиотекаря' "$stage/Contents/Info.plist"
plutil -replace CFBundleShortVersionString -string "$version" "$stage/Contents/Info.plist"
echo "APP: $stage"
