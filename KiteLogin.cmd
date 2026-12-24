@echo off
setlocal
cd /d "%~dp0"
where kite.exe >nul 2>&1
if not errorlevel 1 (
  kite.exe auth login
) else (
  if not exist tools\kite.exe powershell.exe -NoProfile -File .\InstallKite.ps1
  if exist tools\kite.exe tools\kite.exe auth login
)
if errorlevel 1 echo Check your Kite installation and Windows application policy. See README.md.
pause
