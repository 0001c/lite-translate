@echo off
chcp 65001 >nul
cd /d "%~dp0"
where python >nul 2>nul
if %errorlevel% neq 0 (
    echo 未找到 python.exe，请检查 Python 环境变量。
    pause
    exit /b 1
)
python -m lite_translate.startup --toggle
pause
