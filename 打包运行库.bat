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
"%PYTHON%" "video_subtitle_app\build_runtime_packs.py"
if errorlevel 1 (
    echo [失败] 运行库打包失败
    pause
    exit /b 1
)
echo [完成] 输出：video_subtitle_app\runtime_packs\
pause
endlocal
