@echo off
setlocal EnableExtensions

REM Builds the leadership staffing dashboard (one HTML file, safe to email) in
REM output\ and opens it. Read-only: works on a copy of staffing.db.

cd /d "%~dp0"

set "PYEXE=%LOCALAPPDATA%\BMFStaffing\venv\Scripts\python.exe"
if not exist "%PYEXE%" set "PYEXE=%~dp0.venv\Scripts\python.exe"
if not exist "%PYEXE%" set "PYEXE=python"

"%PYEXE%" scripts\build_leadership_dashboard.py --open
if errorlevel 1 (
  echo.
  echo Dashboard build failed. See messages above.
  pause
  exit /b 1
)
exit /b 0
