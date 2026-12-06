@echo off
rem ====================================================================
rem  AI Stock Analysis - one-click launcher  (rewritten 2026-11-21)
rem  This file is ASCII-only on purpose: every Chinese message is printed
rem  by tools/launch.py, so the console code page can never garble it.
rem
rem  Usage:   double-click   or   启动.bat --port 8090 --no-open --log-json
rem  Exit:    0 ok / 2 port held by another program / 3 backend not ready
rem ====================================================================
chcp 65001 >nul 2>&1
setlocal EnableExtensions
cd /d "%~dp0"
title AI Stock Analysis

rem Python resolution: AI_STOCK_PYTHON > .venv > python on PATH
set "PY=%AI_STOCK_PYTHON%"
if not defined PY if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
if not defined PY set "PY=python"
if not exist "%PY%" set "PY=python"
set "PYTHONIOENCODING=utf-8"
set "PYTHONUNBUFFERED=1"

"%PY%" "tools\launch.py" %*
set "RC=%ERRORLEVEL%"

if not "%RC%"=="0" (
  echo.
  echo [launcher] exited with code %RC%
  pause
)
endlocal & exit /b %RC%
