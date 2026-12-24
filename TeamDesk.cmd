@echo off
setlocal
cd /d "%~dp0"
call PaperDesk.cmd team
exit /b %errorlevel%
