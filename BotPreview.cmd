@echo off
setlocal
cd /d "%~dp0"
python -X utf8 -B private_bots.py
if errorlevel 1 pause
