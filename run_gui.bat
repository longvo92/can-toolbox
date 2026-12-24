@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo venv missing. run: python -m venv .venv
    exit /b 1
)
.venv\Scripts\python.exe scripts\check_env.py
if errorlevel 1 (
    pause
    exit /b 1
)
.venv\Scripts\python.exe -m can_toolbox %*
