@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
rem Isolated thesis demonstration. Never enables real channels or external model providers.
if /i "%~1"=="--check" goto check
if /i "%~1"=="--no-browser" goto headless
uv run --no-project --python 3.12 --with-requirements "..\requirements.txt" python -B stand.py --no-integrations
goto result
:headless
uv run --no-project --python 3.12 --with-requirements "..\requirements.txt" python -B stand.py --no-integrations --no-browser
goto result
:result
set "result=%errorlevel%"
if not "%result%"=="0" pause
exit /b %result%
:check
rem Check guest and staff availability on the isolated stand without opening an interactive browser.
uv run --no-project --python 3.12 --with-requirements "..\requirements.txt" --with playwright python -B stand.py --no-integrations --verify-concierge
exit /b %errorlevel%
