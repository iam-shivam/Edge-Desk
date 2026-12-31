@echo off
setlocal
cd /d "%~dp0"
set "FIX_PY=python"
if exist ".venv\Scripts\python.exe" set "FIX_PY=.venv\Scripts\python.exe"
echo Edge Desk - independent paper FIX 4.4 loopback test
"%FIX_PY%" -B -m edgedesk.trading.fix_gateway demo
set "RESULT=%ERRORLEVEL%"
if not "%RESULT%"=="0" echo Check your Python 3.11+ installation and local loopback access.
if /i not "%~1"=="--no-pause" pause
exit /b %RESULT%
