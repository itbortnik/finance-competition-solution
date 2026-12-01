@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
if not exist ".venv\Scripts\python.exe" (
  where py >nul 2>nul
  if not errorlevel 1 py -3.13 -m venv .venv
)
if not exist ".venv\Scripts\python.exe" (
  python -m venv .venv
  if errorlevel 1 goto failed
)
if not exist ".venv\installed.ok" (
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 goto failed
  echo installed>".venv\installed.ok"
)
echo Open http://127.0.0.1:8765 after training finishes.
".venv\Scripts\python.exe" module_g.py demo
if errorlevel 1 goto failed
exit /b 0

:failed
echo Startup failed. See Guide.html for the manual commands.
pause
exit /b 1
