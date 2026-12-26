@echo off
setlocal EnableExtensions
set "PYTHONUTF8=1"
set "PYTHONDONTWRITEBYTECODE=1"
pushd "%~dp0..\..\.."
if errorlevel 1 exit /b 1
echo AXON-2: evaluating hotel availability in an isolated LOCAL PostgreSQL.
echo No PMS, messaging channel, or language-model API is used.
echo The published results.json will not be overwritten.
where uv >nul 2>nul
if errorlevel 1 (
  echo Missing uv. See part1\research\availability\README.md for prerequisites.
  set "AXON_STUDY_EXIT=1"
  goto :finish
)
uv run --offline --no-project --python 3.12 --with-requirements requirements.txt python -B part1\research\availability\benchmark.py --repeats 5 --strict
set "AXON_STUDY_EXIT=%ERRORLEVEL%"
:finish
popd
if /I not "%~1"=="--no-pause" pause
exit /b %AXON_STUDY_EXIT%
