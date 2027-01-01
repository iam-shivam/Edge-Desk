@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PAPER_PY=.venv\Scripts\python.exe"
if not exist "%PAPER_PY%" (
    echo Preparing an isolated Python environment for Edge Desk...
    python -m venv .venv
    if errorlevel 1 goto error
)
if not exist ".venv\paper-requirements.txt" goto install
fc /b requirements.txt ".venv\paper-requirements.txt" >nul
if errorlevel 1 goto install
goto launch
:install
echo Installing paper-trading dependencies into .venv...
"%PAPER_PY%" -m ensurepip --upgrade
if errorlevel 1 goto error
"%PAPER_PY%" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto error
copy /y requirements.txt ".venv\paper-requirements.txt" >nul
:launch
echo FIX 4.4 simulator: http://127.0.0.1:8787/#fix
echo Paper clearing and netting  http://127.0.0.1:8787/#clearing
echo Margin Centre  http://127.0.0.1:8787/#margin
echo Trade lifecycle  http://127.0.0.1:8787/#lifecycle
echo Financial history  http://127.0.0.1:8787/#accounting
echo Simulated market depth: http://127.0.0.1:8787/#depth
echo Exchange recovery: http://127.0.0.1:8787/#exchange-recovery
echo Execution quality: http://127.0.0.1:8787/#execution-quality
echo Daily close: http://127.0.0.1:8787/#daily-close
echo Event monitor: http://127.0.0.1:8787/#events
echo Recovery centre: http://127.0.0.1:8787/#recovery
echo System health: http://127.0.0.1:8787/#health
if /i "%~1"=="team" goto team
echo Starting the local simulator. No real orders.
echo Backtesting: http://127.0.0.1:8787/#backtest
echo Experiment tracker: http://127.0.0.1:8787/#experiments
echo Settlement: http://127.0.0.1:8787/#settlement
echo Financial audit: http://127.0.0.1:8787/#audit
echo Market replay: http://127.0.0.1:8787/#replay
echo Portfolio risk: http://127.0.0.1:8787/#risk
echo Derivatives lab: http://127.0.0.1:8787/#derivatives
echo Live stream tab: http://127.0.0.1:8787/#stream
echo Open http://127.0.0.1:8787/ when startup completes. Press Ctrl+C to stop.
"%PAPER_PY%" -B paper_api.py --source demo
if errorlevel 1 goto error
exit /b 0
:team
echo Starting Team Desk. Sign in at http://127.0.0.1:8787/#access
echo Reconciliation inbox: http://127.0.0.1:8787/#cases
echo Workspaces: http://127.0.0.1:8787/#workspaces
echo API keys: http://127.0.0.1:8787/#keys
echo Usage and limits: http://127.0.0.1:8787/#usage
echo The first launch prompts for a new administrator in this terminal.
"%PAPER_PY%" -B paper_api.py --source demo --team --setup
if errorlevel 1 goto error
exit /b 0
:error
echo Cannot start Paper Desk. Check Python 3.11 or newer, dependencies and port 8787.
pause
exit /b 1
