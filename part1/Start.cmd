@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
rem Normal web chat: uses the configured Gemini key, never starts Telegram by default.
if /i "%~1"=="--check" goto check
if /i "%~1"=="--channels" goto channels
if /i "%~1"=="--no-browser" goto webheadless
uv run --no-project --python 3.12 --with-requirements "..\requirements.txt" python -B stand.py --web-only
goto result
:webheadless
uv run --no-project --python 3.12 --with-requirements "..\requirements.txt" python -B stand.py --web-only --no-browser
goto result
:channels
rem Explicit opt-in to the separately configured Telegram polling mode.
uv run --no-project --python 3.12 --with-requirements "..\requirements.txt" python -B stand.py --channels
goto result
:result
set "result=%errorlevel%"
if not "%result%"=="0" pause
exit /b %result%
:check
rem Automated smoke never reads credentials or invokes a real provider.
uv run --no-project --python 3.12 --with-requirements "..\requirements.txt" --with playwright python -B stand.py --verify-concierge
exit /b %errorlevel%
