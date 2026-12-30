@echo off
setlocal EnableExtensions DisableDelayedExpansion
cd /d "%~dp0"
set "M6_ACTION=play"
scripts\m6-install.cmd %*
