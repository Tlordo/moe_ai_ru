@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

rem Портативный Python из папки проекта (без записи на C:)
set "PY=%~dp0python\python.exe"
if not exist "%PY%" set "PY=D:\ii2\_tmp\py\python.exe"
if exist "%PY%" (
  "%PY%" "%~dp0main.py"
) else (
  python "%~dp0main.py"
)

if errorlevel 1 (
  echo.
  echo [Ошибка] Программа завершилась с кодом %errorlevel%.
  echo Проверьте, что установлен Python и доступны зависимости (PySide6, requests).
  echo.
  pause
)

endlocal
