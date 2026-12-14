@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "PY=%~dp0python\python.exe"
if not exist "%PY%" set "PY=D:\ii2\_tmp\py\python.exe"
if exist "%PY%" (
  "%PY%" "%~dp0tools\open_live2d_debug.py"
) else (
  python "%~dp0tools\open_live2d_debug.py"
)
pause
endlocal
