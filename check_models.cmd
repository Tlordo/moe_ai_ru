@echo off
rem Проверка Live2D-моделей в models\live2d: каких файлов не хватает.
chcp 65001 >nul
cd /d "%~dp0"
"%~dp0python\python.exe" "%~dp0tools\check_live2d_models.py"
pause
