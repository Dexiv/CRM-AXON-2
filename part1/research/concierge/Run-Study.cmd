@echo off
setlocal EnableExtensions
set "PYTHONUTF8=1"
set "PYTHONDONTWRITEBYTECODE=1"
pushd "%~dp0..\..\.."
if errorlevel 1 exit /b 1
echo AXON-2: LOCAL synthetic evidence comparison, NOT an LLM benchmark.
echo No API calls. No hotel records. Published result files are not overwritten.
where uv >nul 2>nul
if errorlevel 1 (
  echo Missing uv. See part1\research\concierge\README.md.
  set "AXON_STUDY_EXIT=1"
  goto :finish
)
uv run --offline --no-project --python 3.12 --with-requirements requirements.txt python -B part1\research\concierge\study.py --strict
set "AXON_STUDY_EXIT=%ERRORLEVEL%"
:finish
popd
if /I not "%~1"=="--no-pause" pause
exit /b %AXON_STUDY_EXIT%
