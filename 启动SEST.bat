@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0sest_app\editor_main.py" %*
endlocal
