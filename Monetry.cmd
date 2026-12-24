@echo off
setlocal
cd /d "%~dp0"
if exist "..\..\work\monetry\.venv\Scripts\python.exe" (
  cd /d "..\..\work\monetry"
  goto run
)
if not exist "local\monetry\app.py" (
  if not exist local mkdir local
  git clone https://github.com/phadmahadev-ops/monetery-terminal.git local\monetry
  if errorlevel 1 goto end
  git -C local\monetry checkout --detach 814f7f20ec8e86ccd29beec486413cad76f1bcdc
  if errorlevel 1 goto end
)
cd /d local\monetry
if not exist ".venv\Scripts\python.exe" (
  python -m venv .venv
  if errorlevel 1 goto end
)
.venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 goto end
:run
if not exist data mkdir data
echo Local Monetry at http://127.0.0.1:8810/terminal.html
echo The independent Monetry swing lab requires its separate install.bat history setup.
.venv\Scripts\python.exe -u app.py
:end
pause
