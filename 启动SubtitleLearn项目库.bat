@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0video_subtitle_app\main.py" --main
endlocal
