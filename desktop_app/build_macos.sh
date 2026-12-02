#!/usr/bin/env bash
# Сборка .dmg для macOS. Запускать только на macOS (Intel или Apple Silicon).
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
root="$(cd "$here/.." && pwd)"
version="$(node -p "require('$here/electron/package.json').version")"
stage="$(ls -d "$here"/build/release/Pomoshchnik-bibliotekarya-$version-*.app 2>/dev/null | sort | tail -n 1)"
if [ -z "${stage:-}" ]; then
  echo "Сначала build_release_mac.sh — нет папки выпуска $version" >&2
  exit 1
fi
out="$root/data/releases/desktop"
mkdir -p "$out"
cd "$here/electron"
CSC_IDENTITY_AUTO_DISCOVERY="${CSC_IDENTITY_AUTO_DISCOVERY:-false}" \
  ./node_modules/.bin/electron-builder --mac dmg --prepackaged "$stage" --config builder.json
dmg="$out/Pomoshchnik-bibliotekarya-Setup-$version.dmg"
if [ ! -f "$dmg" ]; then
  echo "Не найден $dmg" >&2
  exit 1
fi
# Сайт отдаёт файл с именем Pomoshchnik-bibliotekarya-<версия>.dmg
mv -f "$dmg" "$out/Pomoshchnik-bibliotekarya-$version.dmg"
echo "DMG: $out/Pomoshchnik-bibliotekarya-$version.dmg"
