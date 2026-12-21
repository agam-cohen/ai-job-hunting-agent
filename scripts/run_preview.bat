@echo off
REM Run the agent without sending email. Output -> logs\preview.log
cd /d "%~dp0.."
set PYTHONUTF8=1
if not exist logs mkdir logs
".venv\Scripts\python.exe" -m jobagent run --no-notify >> logs\preview.log 2>&1
