@echo off
title Interview Explorer
cd /d "%~dp0"
set "PATH=%USERPROFILE%\.local\bin;%LOCALAPPDATA%\Programs\Ollama;%PATH%"
echo Starting Interview Explorer. The app opens in your browser.
echo Keep this window open while you use the app. Close it to stop the app.
echo.
uv run --no-dev python -m backend --open
echo.
pause
