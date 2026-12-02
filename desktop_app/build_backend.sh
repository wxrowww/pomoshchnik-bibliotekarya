#!/usr/bin/env bash
# Встроенный веб-сервер для macOS/Linux, как в Windows-сборке.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
root="$(cd "$here/.." && pwd)"
out_dir="$here/build/backend"
mkdir -p "$out_dir"
cd "$root"
main_web="$root/web (1).py"
[ -f "$main_web" ] || { echo 'Основной код web (1).py не найден' >&2; exit 1; }
python3 -m PyInstaller --noconfirm --clean --onedir --console \
  --name FSEMBackend \
  --hidden-import worker_core \
  --hidden-import engineio.async_drivers.threading \
  --distpath "$out_dir" \
  --workpath "$here/build/pyinstaller-work" \
  --specpath "$here/build" \
  "$main_web"
echo "BACKEND: $out_dir/FSEMBackend/FSEMBackend"
