@echo off
rem Double-click this file to install Interview Explorer. It runs install.ps1 from this folder.
title Interview Explorer setup
cd /d "%~dp0"
if not exist "%~dp0install.ps1" (
  echo This file needs the rest of the Interview Explorer folder next to it.
  echo Extract the zip first. Right-click the zip, choose Extract All, open the extracted folder,
  echo then double-click Install Interview Explorer there.
  echo.
  pause
  exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1"
if errorlevel 1 (
  echo.
  echo The setup stopped before the end. The lines above say why.
  echo Fix that, then double-click Install Interview Explorer again. Finished steps are kept.
  echo.
  pause
  exit /b 1
)
