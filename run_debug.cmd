@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "PY=%~dp0python\python.exe"
if not exist "%PY%" set "PY=D:\ii2\_tmp\py\python.exe"
set "LOG=%~dp0data\run.log"
if exist "%PY%" (
  "%PY%" "%~dp0main.py" > "%LOG%" 2>&1
) else (
  python "%~dp0main.py" > "%LOG%" 2>&1
)
echo Exit code: %errorlevel%>>"%LOG%"
echo Log saved to %LOG%
pause
endlocal
