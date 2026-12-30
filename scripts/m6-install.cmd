@echo off
setlocal EnableExtensions DisableDelayedExpansion
cd /d "%~dp0.."
if not defined M6_ACTION set "M6_ACTION=setup"
set "M6_KIND="
if "%M6_ACTION%"=="trial" (
  set "M6_ACTION=play"
  set "M6_KIND=--kind candidates"
)
set "PYTHON_MANAGER_AUTOMATIC_INSTALL=false"
set "PYLAUNCHER_ALLOW_INSTALL="
set "PYLAUNCHER_ALWAYS_INSTALL="
set "M6_PY="
set "M6_SWITCH="
rem Prefer an existing project interpreter with both packages. No installer runs on this path.
for %%P in (".venv-m6\Scripts\python.exe" ".venv-m3\Scripts\python.exe") do if not defined M6_PY if exist "%%~P" (
  "%%~P" -B -I -c "import sys,importlib.util as u; assert sys.version_info >= (3,10) and u.find_spec('numpy') and u.find_spec('torch')" >nul 2>&1
  if not errorlevel 1 set "M6_PY=%%~P"
)
if defined M6_PY goto run
rem Only probe existing Python runtimes. Do not let a missing runtime trigger a download.
where.exe py.exe >nul 2>&1
if not errorlevel 1 for %%V in (3.13 3.12 3.14 3.11 3.10) do if not defined M6_PY (
  py.exe -%%V -B -I -c "import sys,struct; assert struct.calcsize('P') == 8 and sys.implementation.name == 'cpython'" >nul 2>&1
  if not errorlevel 1 (
    set "M6_PY=py.exe"
    set "M6_SWITCH=-%%V"
  )
)
if defined M6_PY goto run
for /f "delims=" %%P in ('where.exe python.exe 2^>nul ^| findstr.exe /i /v /c:"WindowsApps"') do if not defined M6_PY (
  "%%P" -B -I -c "import sys,struct; assert (3,10) <= sys.version_info[:2] <= (3,14) and sys.implementation.name == 'cpython' and struct.calcsize('P') == 8" >nul 2>&1
  if not errorlevel 1 set "M6_PY=%%P"
)
if defined M6_PY goto run
for /f "tokens=2 delims=:" %%C in ('chcp') do set "M6_CP=%%C"
chcp 65001 >nul
type scripts\m6-install-guide.txt
if defined M6_CP chcp %M6_CP% >nul
set "M6_RESULT=2"
goto done
:run
"%M6_PY%" %M6_SWITCH% -B -I -u -X utf8 scripts\m6-install.py %M6_ACTION% %M6_KIND% %*
set "M6_RESULT=%ERRORLEVEL%"
:done
if "%~1"=="" if "%M6_ACTION%"=="console" if not "%M6_RESULT%"=="0" pause
if "%~1"=="" if "%M6_ACTION%"=="setup" pause
if "%~1"=="" if "%M6_ACTION%"=="train" pause
if "%~1"=="" if "%M6_ACTION%"=="league" pause
if "%~1"=="" if "%M6_ACTION%"=="play" if not "%M6_RESULT%"=="0" pause
exit /b %M6_RESULT%
