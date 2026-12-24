@echo off
setlocal
cd /d "%~dp0"
echo Start your trusted local OpenAlgo service on 127.0.0.1:5000 first.
echo The optional Edge Desk instance will use http://127.0.0.1:8766/
echo Stop your usual Edge Desk worker before starting this one.
python -B -X utf8 openalgo_start.py
pause
