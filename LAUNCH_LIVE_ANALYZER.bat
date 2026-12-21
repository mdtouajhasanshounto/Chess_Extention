@echo off
setlocal
set "ROOT=%~dp0"
set "PYTHONDONTWRITEBYTECODE=1"
set "PYTHON_EXE="

if exist "%ROOT%.venv\Scripts\python.exe" set "PYTHON_EXE=%ROOT%.venv\Scripts\python.exe"
if not defined PYTHON_EXE if exist "D:\CHESS\.venv\Scripts\python.exe" set "PYTHON_EXE=D:\CHESS\.venv\Scripts\python.exe"
if not defined PYTHON_EXE where py >nul 2>nul && set "PYTHON_EXE=py -3"
if not defined PYTHON_EXE where python >nul 2>nul && set "PYTHON_EXE=python"

if not defined PYTHON_EXE (
  echo Python not found.
  echo Install Python 3.11+ or place a .venv folder inside this package.
  pause
  exit /b 1
)

%PYTHON_EXE% -B "%ROOT%live_browser_analyzer.py"
if errorlevel 1 pause
