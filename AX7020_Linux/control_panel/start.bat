@echo off
cd /d "%~dp0"
set "PYTHONUTF8=1"
if not exist settings.json copy /y settings.example.json settings.json >nul
python -B app.py
if errorlevel 1 pause
