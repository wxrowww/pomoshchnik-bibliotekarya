#!/usr/bin/env bash
# Запуск sverka-fsem.ru на Linux/macOS
cd "$(dirname "$0")" || exit 1
PY=python3
if [ -d "venv" ]; then
  # использовать локальное окружение, если оно есть
  # shellcheck disable=SC1091
  source venv/bin/activate
fi
echo "Запуск sverka-fsem.ru (порт из .env)..."
exec "$PY" 'web (1).py'
