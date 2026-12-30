@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "PYTHON=%~dp0.venv\Scripts\python.exe"
if not exist "%PYTHON%" (
    echo [错误] 未找到 .venv\Scripts\python.exe
    echo 请先按 README 创建 Python 3.10.10 虚拟环境并安装 requirements.txt
    pause
    exit /b 1
)
set "PYTHONIOENCODING=utf-8"
set "PYTHONUTF8=1"
"%PYTHON%" "%~dp0video_subtitle_app\build_subtitlelearn.py" %*
pause
endlocal
