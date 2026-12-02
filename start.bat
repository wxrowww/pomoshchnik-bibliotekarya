@echo off
chcp 65001 >nul
cd /d "%~dp0"
title sverka-fsem.ru
echo Запуск sverka-fsem.ru на порту из .env (по умолчанию 5673)...
python "web (1).py"
pause
