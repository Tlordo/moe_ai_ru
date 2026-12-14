@echo off
rem Запуск «Моё-АИ (RU)» без окна консоли.
cd /d "%~dp0"
if not exist "%~dp0python\pythonw.exe" goto :need_install
if not exist "%~dp0lib\PySide6" goto :need_install
start "" "%~dp0python\pythonw.exe" "%~dp0main.py"
exit /b 0

:need_install
chcp 65001 >nul
echo Зависимости программы ещё не установлены.
echo Сейчас запустится установка (нужен интернет, около 500 МБ).
echo.
call "%~dp0install.cmd"
if exist "%~dp0lib\PySide6" start "" "%~dp0python\pythonw.exe" "%~dp0main.py"
