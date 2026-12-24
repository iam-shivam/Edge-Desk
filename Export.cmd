@echo off
cd /d "%~dp0"
python -B terminal.py --snapshot
if not errorlevel 1 start "" "Snapshot.html"
pause
