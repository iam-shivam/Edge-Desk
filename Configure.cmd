@echo off
setlocal
echo Edge Desk personal automation
echo.
echo  1   Set up NSE bots, scheduled updates and data source
echo  2   Run now with saved settings, or public data with bots off
echo  3   Enable automatic launch at your next Windows sign-in
echo  4   Stop and remove the sign-in task, keeping preferences
echo  Q   Quit
echo.
echo For NSE Telegram or WhatsApp without Kite, choose 1 then Public.
echo.
choice /C 1234Q /N /M "Select an action [1, 2, 3, 4, Q] "
if errorlevel 5 exit /b 0
if errorlevel 4 goto remove
if errorlevel 3 goto enable
if errorlevel 2 goto run
if errorlevel 1 goto setup
exit /b 1
:setup
set "MODE=-Configure"
goto launch
:run
set "MODE=-Run"
goto launch
:enable
set "MODE=-Enable"
goto launch
:remove
set "MODE=-Disable"
:launch
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -File "%~dp0Automation.ps1" %MODE%
set "RESULT=%ERRORLEVEL%"
pause
exit /b %RESULT%
