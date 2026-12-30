@echo off
setlocal EnableExtensions DisableDelayedExpansion
cd /d "%~dp0"
set "M6_ACTION=trial"
scripts\m6-install.cmd %*
