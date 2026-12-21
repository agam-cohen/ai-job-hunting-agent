@echo off
REM Daily run used by Windows Task Scheduler. Safe to double-click for a manual run.
cd /d "%~dp0.."
set PYTHONUTF8=1
if not exist ".venv\Scripts\python.exe" (
  echo .venv missing - run scripts\install.ps1 first >> logs\scheduler.log
  exit /b 1
)
echo ==== %date% %time% ==== >> logs\scheduler.log
".venv\Scripts\python.exe" -m jobagent run >> logs\scheduler.log 2>&1
exit /b %errorlevel%
