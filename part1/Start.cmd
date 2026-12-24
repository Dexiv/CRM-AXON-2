@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
uv run --no-project --python 3.12 --with-requirements "..\requirements.txt" python -B stand.py
if errorlevel 1 pause
endlocal
