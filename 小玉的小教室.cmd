@echo off
setlocal
chcp 65001 >nul
set "PY=%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" -I -X utf8 "%~dp0classroom.py" --open
if errorlevel 1 pause
