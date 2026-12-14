@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Установка зависимостей «Моё-АИ (RU)» в папку программы...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\install.ps1" %*
if errorlevel 1 (
  echo.
  echo [Ошибка] Установка не завершена. Проверьте интернет и запустите install.cmd ещё раз.
)
echo.
pause
