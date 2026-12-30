@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] 未找到 .venv，请先按 README 创建 Python 3.10 虚拟环境。
    pause
    exit /b 1
)
".venv\Scripts\python.exe" prepare_cohere_runtime.py
echo.
pause
