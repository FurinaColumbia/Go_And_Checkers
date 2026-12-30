@echo off
setlocal
cd /d "%~dp0"
set "CHIQI_LAB=1"
node ai/cli.js menu
if not "%errorlevel%"=="73" goto done
set "PYTHON=.venv-m3\Scripts\python.exe"
if not exist "%PYTHON%" set "PYTHON=python"
"%PYTHON%" -X utf8 -u -m ai.m3.cli menu
:done
pause
