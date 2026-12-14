@echo off
rem Запуск с консолью: ошибки видны сразу и сохраняются в data\logs\console.log
chcp 65001 >nul
cd /d "%~dp0"
if not exist "%~dp0python\python.exe" (
  echo Сначала запустите install.cmd
  pause
  exit /b 1
)
if not exist "%~dp0data\logs" mkdir "%~dp0data\logs"
"%~dp0python\python.exe" "%~dp0main.py" 2>&1 | powershell -NoProfile -Command "$input | Tee-Object -FilePath '%~dp0data\logs\console.log'"
echo.
echo Код выхода: %errorlevel%. Журналы: data\logs\app.log и data\logs\console.log
pause
