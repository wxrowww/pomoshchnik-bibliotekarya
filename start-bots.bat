@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Запуск ботов (ИИ и распознавание фото) в отдельных окнах...
start "botserver" cmd /k python botserver.py
start "google_bot" cmd /k python google_bot.py
echo Если боты не нужны — просто закройте их окна.
pause
