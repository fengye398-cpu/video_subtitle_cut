@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "PYTHON=%CD%\.venv\Scripts\python.exe"
if not exist "%PYTHON%" (
    echo [错误] 未找到 .venv\Scripts\python.exe
    pause
    exit /b 1
)
"%PYTHON%" "video_subtitle_app\build_cohere_pack.py"
if errorlevel 1 (
    pause
    exit /b 1
)
pause
endlocal
