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

set "PATH=%~dp0.venv\Scripts;%PATH%"
set "PYTHONIOENCODING=utf-8"
set "PYTHONUTF8=1"

"%PYTHON%" -c "import sounddevice" >nul 2>nul
if errorlevel 1 (
    echo [失败] 缺少影子跟读录音依赖 sounddevice。
    echo 请先执行：.venv\Scripts\python.exe -m pip install -r requirements.txt
    pause
    exit /b 1
)

if not exist "%CD%\video_subtitle_app\tools\LocalASR\cohere\transcribe_cpp\__init__.py" (
    echo [失败] 缺少 Cohere 本地识别运行库。
    echo 请先运行 准备Cohere运行库.bat，然后重试。
    pause
    exit /b 1
)

echo ============================================================
echo  [1/2] 从源码构建 JP_ANNOTATOR
echo ============================================================
"%PYTHON%" "video_subtitle_app\build_jp_annotator.py"
if errorlevel 1 (
    echo.
    echo [失败] JP_ANNOTATOR 构建失败。
    pause
    exit /b 1
)

echo.
echo ============================================================
echo  [2/2] 打包 SubtitleLearn
echo ============================================================
"%PYTHON%" "video_subtitle_app\build_subtitlelearn.py" %*
if errorlevel 1 (
    echo.
    echo [失败] SubtitleLearn 打包失败。
    pause
    exit /b 1
)

if not exist "%CD%\video_subtitle_app\dist\SubtitleLearn\SubtitleLearn.exe" (
    echo [失败] 缺少主程序：video_subtitle_app\dist\SubtitleLearn\SubtitleLearn.exe
    pause
    exit /b 1
)
if not exist "%CD%\video_subtitle_app\dist\SubtitleLearn\tools\JP_ANNOTATOR\JP_ANNOTATOR.exe" (
    echo [失败] 缺少 JP_ANNOTATOR：video_subtitle_app\dist\SubtitleLearn\tools\JP_ANNOTATOR\JP_ANNOTATOR.exe
    pause
    exit /b 1
)

if exist "%CD%\video_subtitle_app\build_jp" rmdir /s /q "%CD%\video_subtitle_app\build_jp"
if exist "%CD%\video_subtitle_app\jp_annotator_dist" rmdir /s /q "%CD%\video_subtitle_app\jp_annotator_dist"
if exist "%CD%\video_subtitle_app\tools\JP_ANNOTATOR" rmdir /s /q "%CD%\video_subtitle_app\tools\JP_ANNOTATOR"

echo.
echo ============================================================
echo  打包完成
echo  输出目录：video_subtitle_app\dist\SubtitleLearn
echo ============================================================
echo.
pause
endlocal
