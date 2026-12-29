@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

set "PYTHON=%CD%\.venv\Scripts\python.exe"
if not exist "%PYTHON%" (
    echo [错误] 未找到 .venv\Scripts\python.exe
    echo 请先在当前目录创建 Python 3.10.10 虚拟环境并安装 requirements-all.txt
    pause
    exit /b 1
)

set "PATH=%CD%\.venv\Scripts;%PATH%"
set "PYTHONIOENCODING=utf-8"
set "PYTHONUTF8=1"

REM 只允许在 .venv 中打包；先用一次写入检测给出明确错误。
"%PYTHON%" -c "from pathlib import Path; p=Path('video_subtitle_app')/'.build_write_test'; p.write_text('ok'); p.unlink()" >nul 2>nul
if errorlevel 1 (
    echo [ERROR] .venv Python cannot write project files.
    echo Move or recreate .venv outside a protected folder, then retry.
    echo Do not build with the system Python; it makes the package larger.
    pause
    exit /b 1
)

REM 影子跟读的麦克风录音依赖 sounddevice（PortAudio）。
"%PYTHON%" -c "import sounddevice" >nul 2>nul
if errorlevel 1 (
    echo [失败] 缺少影子跟读录音依赖 sounddevice。
    echo 请先在项目目录执行：
    echo     .venv\Scripts\python.exe -m pip install -r requirements-all.txt
    pause
    exit /b 1
)

REM Cohere 本地识别运行库：缺文件时程序会报“未安装 Cohere 运行库”。
REM 在构建前检查，避免打出不完整的包。
if not exist "%CD%\video_subtitle_app\tools\LocalASR\cohere\transcribe_cpp\__init__.py" (
    echo [失败] 缺少 Cohere 本地识别运行库文件。
    echo 请把 video_subtitle_app\SubtitleLearn-Cohere-Pack.zip 解压到 video_subtitle_app\tools\LocalASR\
    pause
    exit /b 1
)

if exist "%CD%\video_subtitle_app\dist\SubtitleLearn\data" (
    echo [提示] 打包会清理 dist\SubtitleLearn\data（AI 规则/状态等）
    echo        日志已放到用户目录，不受这次清理影响。
    echo.
)

echo ============================================================
echo  [1/2] 打包主程序 SubtitleLearn
echo ============================================================
"%PYTHON%" "video_subtitle_app\build_config.py"
if errorlevel 1 (
    echo.
    echo [失败] 主程序打包失败。
    pause
    exit /b 1
)

echo.
echo ============================================================
echo  [2/2] 打包注音工具 JP_ANNOTATOR
echo ============================================================
"%PYTHON%" "video_subtitle_app\build_jp_annotator.py"
if errorlevel 1 (
    echo.
    echo [失败] 注音工具打包失败。
    echo 请确认已安装 requirements-all.txt 中的注音依赖。
    pause
    exit /b 1
)

echo.
echo ============================================================
echo  检查打包结果
echo ============================================================
set "DIST=%CD%\video_subtitle_app\dist\SubtitleLearn"
if not exist "%DIST%\SubtitleLearn.exe" (
    echo [失败] 缺少主程序：%DIST%\SubtitleLearn.exe
    pause
    exit /b 1
)
if not exist "%DIST%\tools\JP_ANNOTATOR\JP_ANNOTATOR.exe" (
    echo [失败] 缺少注音工具：%DIST%\tools\JP_ANNOTATOR\JP_ANNOTATOR.exe
    pause
    exit /b 1
)
if not exist "%DIST%\_internal\icons\about_banner.png" (
    echo [失败] 缺少关于页图片：_internal\icons\about_banner.png
    pause
    exit /b 1
)
if not exist "%DIST%\_internal\icons\app_icon.ico" (
    echo [警告] 没有找到运行时图标文件：_internal\icons\app_icon.ico
)
if not exist "%DIST%\tools\LocalASR\cohere\transcribe_cpp\__init__.py" (
    echo [失败] 分发包缺少 Cohere 本地识别运行库文件。
    echo 请检查 tools\LocalASR\cohere 是否完整。
    pause
    exit /b 1
)
echo [OK] 主程序、注音工具、关于页图片均已生成

REM 分发包隐私检查：不携带开发机上的个人注音规则/替换规则。
if exist "%DIST%\tools\JP_ANNOTATOR\context_rules.txt" del /q "%DIST%\tools\JP_ANNOTATOR\context_rules.txt"
if exist "%DIST%\tools\JP_ANNOTATOR\replacement_rules.txt" del /q "%DIST%\tools\JP_ANNOTATOR\replacement_rules.txt"
if exist "%DIST%\tools\JP_ANNOTATOR\_internal\context_rules.txt" del /q "%DIST%\tools\JP_ANNOTATOR\_internal\context_rules.txt"
if exist "%DIST%\tools\JP_ANNOTATOR\_internal\replacement_rules.txt" del /q "%DIST%\tools\JP_ANNOTATOR\_internal\replacement_rules.txt"
echo [CLEAN] 个人注音规则/替换规则未进入分发包

REM 本地 ASR 只分发运行库，模型由用户自行导入。
if exist "%DIST%\tools\LocalASR\models\*.bin" del /q "%DIST%\tools\LocalASR\models\*.bin"
if exist "%DIST%\tools\LocalASR\models\*.gguf" del /q "%DIST%\tools\LocalASR\models\*.gguf"
if exist "%DIST%\tools\LocalASR\models\*.pt" del /q "%DIST%\tools\LocalASR\models\*.pt"
if exist "%DIST%\tools\LocalASR\models\*.safetensors" del /q "%DIST%\tools\LocalASR\models\*.safetensors"
if not exist "%DIST%\tools\LocalASR\models\README.txt" (
    if exist "%DIST%\tools\LocalASR\models" echo 把 whisper.cpp 的 GGML 模型（*.bin）放在本目录。>"%DIST%\tools\LocalASR\models\README.txt"
)
echo [CLEAN] 本地 ASR 模型未进入分发包（用户自行导入）

echo.
echo ============================================================
echo  打包完成
echo  输出目录：%DIST%
echo ============================================================
echo.
echo [CLEAN] data / history / watch-later / windowpos / personal paths removed.
echo [PACKAGE] Zip the whole SubtitleLearn folder.
echo        If you launched the package for testing, rebuild it or delete
echo        dist\SubtitleLearn\data before zipping.
echo.

REM 构建中间目录只用于本次打包，完成后删除，只保留源码和 dist 分发包。
if exist "%CD%\video_subtitle_app\build" rmdir /s /q "%CD%\video_subtitle_app\build"
if exist "%CD%\video_subtitle_app\build_jp" rmdir /s /q "%CD%\video_subtitle_app\build_jp"
if exist "%CD%\video_subtitle_app\jp_annotator_dist" rmdir /s /q "%CD%\video_subtitle_app\jp_annotator_dist"
echo [CLEAN] build / build_jp / jp_annotator_dist removed.
echo.
pause
endlocal
