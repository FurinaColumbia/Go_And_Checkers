@echo off
setlocal
cd /d "%~dp0"
set "CHIQI_LAB=1"
node ai/cli.js menu
if "%errorlevel%"=="74" goto train
if "%errorlevel%"=="75" goto league
if not "%errorlevel%"=="73" goto done
set "PYTHON=.venv-m3\Scripts\python.exe"
if not exist "%PYTHON%" set "PYTHON=.venv-m6\Scripts\python.exe"
if not exist "%PYTHON%" set "PYTHON=python"
"%PYTHON%" -X utf8 -u -m ai.m3.cli menu
:done
pause
exit /b
:train
set "M6_ACTION=train"
scripts\m6-install.cmd
:league
set "M6_ACTION=league"
scripts\m6-install.cmd
