@echo off
setlocal
cd /d "%~dp0"
set "PYTHON=.venv-m3\Scripts\python.exe"
if not exist "%PYTHON%" set "PYTHON=.venv-m6\Scripts\python.exe"
if not exist "%PYTHON%" set "PYTHON=python"
if not "%~1"=="" goto command
"%PYTHON%" -X utf8 -u -m ai.m3.cli menu
pause
exit /b
:command
"%PYTHON%" -X utf8 -u -m ai.m3.cli %*
exit /b %errorlevel%
