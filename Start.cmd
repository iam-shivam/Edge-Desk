@echo off
setlocal
cd /d "%~dp0"
echo Open http://127.0.0.1:8765 after the worker starts.
powershell.exe -NoProfile -File .\Automation.ps1 -Run
pause
