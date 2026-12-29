@echo off
setlocal enabledelayedexpansion

rem ============================================================
rem  字幕压制.bat  —— 批量版
rem  用法：把 视频 / 字幕 / 整个文件夹 一起拖到本文件上
rem  默认：preset p4、CQ 29（hevc_nvenc），视频与字幕同目录同名自动配对
rem  运行后会询问 CQ 和 preset（直接回车=默认 CQ29 / p4）
rem  CQ 1~51（越小画质越高）；preset p1~p7（p1 最快，p7 最慢）
rem  输出：原文件名_年月日时分秒.mp4（与视频同目录）
rem  完成后自动打开输出目录
rem ============================================================

if "%~1"=="" goto usage
if /i "%~1"=="-h" goto usage
if /i "%~1"=="--help" goto usage
goto start

:usage
echo.
echo  请把 视频 / 字幕 / 文件夹 一起拖到本文件上
echo  拖入后：直接回车或输入 1 = 默认参数(CQ29/p4)；输入 2 = 自定义参数
echo.
pause
exit /b 1

:start
set "CQ=29"
set "PRESET=p4"
set "IDX=0"
set "OKCOUNT=0"
set "FAILCOUNT=0"
set "T_ALL0=0"
set "T_ALL1=0"
for /f %%t in ('powershell -NoProfile -Command "[DateTimeOffset]::Now.ToUnixTimeSeconds()"') do set "T_ALL0=%%t"
set "LASTOUT="
set "LIST=%TEMP%\vl_list_%RANDOM%.txt"
set "VIDEOLIST=%TEMP%\vl_videos_%RANDOM%.txt"
set "OUTDIRS=%TEMP%\vl_outdirs_%RANDOM%.txt"
set "SUBLIST=%TEMP%\vl_subs_%RANDOM%.txt"
del /q "!LIST!" "!VIDEOLIST!" "!OUTDIRS!" "!SUBLIST!" 2>nul

rem ============ 第一遍：收集输入（-cq/-preset 可选；没给就稍后弹问） ============
set "CQ_SET="
set "PRESET_SET="
:parse1
if "%~1"=="" goto ask
set "a1=%~1"
if /i "!a1!"=="-cq" (
    set "CQ=%~2"
    set "CQ_SET=1"
    shift
    shift
    goto parse1
)
if /i "!a1!"=="-preset" (
    set "PRESET=%~2"
    set "PRESET_SET=1"
    shift
    shift
    goto parse1
)
echo %~1>> "!LIST!"
set "fe=%~1"
set "fe=!fe:~-4!"
if /i "!fe!"==".ass" echo %~1>> "!SUBLIST!"
if /i "!fe!"==".srt" echo %~1>> "!SUBLIST!"
shift
goto parse1

rem ============ 分支：默认参数（回车一下就走） / 自定义参数（连续回车两次） ============
:ask
echo.
echo  ==============================================
echo   1  = 默认参数（CQ 29, preset p4）
echo   2  = 自定义参数（自己输 CQ 和 preset）
echo  ==============================================
set "sel="
set /p "sel=请选择 [默认/自定义]: "
set "sel=!sel: =!"
if "!sel!"=="2" goto custom
rem 其他任何输入（含空回车）都走默认参数
set "CQ=29"
set "PRESET=p4"
echo  使用默认参数 CQ=29 preset=p4
goto :param_done

:custom
rem 自定义：连续两次输入，第一次 CQ，第二次 preset；空=默认
set "CQ="
set /p "CQ=输入 CQ (1~51，越小越清晰；默认 29，直接回车): "
set "CQ=!CQ: =!"
set "PRESET="
set /p "PRESET=输入 preset (p1 最快~p7 最慢；默认 p4，直接回车): "
set "PRESET=!PRESET: =!"
if "!CQ!"=="" set "CQ=29"
if "!PRESET!"=="" set "PRESET=p4"

:param_done
rem ---- 非法/空值兜底：CQ 必须是 1~51，preset 必须是 p1~p7 ----
set "CQOK=0"
for /l %%c in (1,1,51) do if "!CQ!"=="%%c" set "CQOK=1"
if not "!CQOK!"=="1" set "CQ=29"
set "POK=0"
for %%p in (p1 p2 p3 p4 p5 p6 p7) do if /i "!PRESET!"=="%%p" set "POK=1"
if not "!POK!"=="1" set "PRESET=p4"
echo.
echo  使用 CQ=!CQ!  preset=!PRESET!
goto pass2
rem ============ 第二遍：展开输入（文件 / 文件夹）成视频清单 ============
:pass2
set "VIDEO_COUNT=0"
if not exist "!LIST!" goto novideo
for /f "usebackq delims=" %%L in ("!LIST!") do call :expand "%%L"

if not exist "!VIDEOLIST!" goto novideo
for /f "usebackq delims=" %%L in ("!VIDEOLIST!") do (
    if not "%%L"=="" set /a VIDEO_COUNT+=1
)
if !VIDEO_COUNT! LEQ 0 goto novideo

echo.
echo  找到 !VIDEO_COUNT! 个视频，开始批量压制（CQ=!CQ!, preset=!PRESET!）
echo.

rem ============ 逐个视频压制 ============
for /f "usebackq delims=" %%V in ("!VIDEOLIST!") do call :process_one "%%V"

echo.
echo  ==========================================
echo   完成：成功 !OKCOUNT! 个，失败 !FAILCOUNT! 个
for /f %%t in ('powershell -NoProfile -Command "[DateTimeOffset]::Now.ToUnixTimeSeconds()"') do set "T_ALL1=%%t"
set /a T_USED=T_ALL1-T_ALL0
set /a T_M=T_USED/60
set /a T_S=!T_USED!%%60
echo   总耗时：!T_USED! 秒（约 !T_M! 分 !T_S! 秒）
echo  ==========================================
echo.
rem ---- 非批量（只压 1 个）：选中输出文件；批量：只打开一次输出目录 ----
if "!OKCOUNT!"=="1" if "!VIDEO_COUNT!"=="1" (
    if exist "!LASTOUT!" (
        echo  已选中输出文件: !LASTOUT!
        start "" explorer /select,"!LASTOUT!"
        goto :done_open
    )
)
rem 批量：去重后只打开第一个目录，避免开多个窗口；所有目录仍显示出来
if exist "!OUTDIRS!" (
    set "FIRSTDIR="
    for /f "usebackq delims=" %%D in ("!OUTDIRS!") do (
        if not defined FIRSTDIR set "FIRSTDIR=%%D"
    )
    if defined FIRSTDIR if exist "!FIRSTDIR!" (
        echo  打开输出目录: !FIRSTDIR!
        start "" explorer "!FIRSTDIR!"
    )
    rem 列出所有输出目录（去重）
    echo  输出文件所在目录：
    set "SEEN=;"
    for /f "usebackq delims=" %%D in ("!OUTDIRS!") do (
        echo !SEEN! | find /i ";%%D;" >nul || (
            echo    %%D
            set "SEEN=!SEEN!%%D;"
        )
    )
)
:done_open

del /q "!LIST!" "!VIDEOLIST!" "!OUTDIRS!" "!SUBLIST!" 2>nul
endlocal
echo.
set /p "WAIT=请按回车键关闭窗口. . ."
exit /b 0

:novideo
echo  [错误] 没有找到视频文件（拖入文件夹或 .mp4/.mkv/.mov/.m4v/.ts）
del /q "!LIST!" "!VIDEOLIST!" "!OUTDIRS!" "!SUBLIST!" 2>nul
endlocal
pause
exit /b 1

rem ============ 展开一个输入项（文件 or 文件夹） ============
:expand
set "it=%~1"
if exist "%it%\" (
    for /r "%it%" %%F in (*.mp4 *.mkv *.mov *.m4v *.ts) do call :add_video "%%~fF"
) else (
    set "fe=%it:~-4%"
    if /i "!fe!"==".mp4" call :add_video "%it%"
    if /i "!fe!"==".mkv" call :add_video "%it%"
    if /i "!fe!"==".mov" call :add_video "%it%"
    if /i "!fe!"==".m4v" call :add_video "%it%"
    if /i "!fe!"==".ts"  call :add_video "%it%"
)
goto :eof

:add_video
set "vf=%~1"
set "fn=%~nx1"
rem 跳过已压好的输出（原文件名_14位数字.mp4）
echo "!fn!" | findstr /R /C:"_[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]\.mp4$" >nul 2>nul
if errorlevel 1 echo !vf!>> "!VIDEOLIST!"
goto :eof

rem ============ 处理单个视频 ============
:process_one
set "VO=%~1"
for /f %%t in ('powershell -NoProfile -Command "[DateTimeOffset]::Now.ToUnixTimeSeconds()"') do set "T_FILE0=%%t"
for %%F in ("%VO%") do (
    set "VDIR=%%~dpF"
    set "VNAME=%%~nxF"
)
set /a IDX+=1
set "BASE=!VNAME:~0,-4!"
set "SUBFILE="
rem 1) 优先：拖入的字幕里找同目录 + 同基名（去掉扩展名）的
if exist "!SUBLIST!" (
    for /f "usebackq delims=" %%S in ("!SUBLIST!") do (
        if not defined SUBFILE (
            set "spath=%%S"
            for %%A in ("%%S") do (
                if /i "%%~dpA"=="!VDIR!" if /i "%%~nA"=="!BASE!" set "SUBFILE=%%~fS"
            )
        )
    )
)
rem 2) 拖入的字幕只有一个（不管叫什么名字）→ 就用它
if not defined SUBFILE (
    set "SUBCOUNT=0"
    if exist "!SUBLIST!" for /f "usebackq delims=" %%S in ("!SUBLIST!") do set /a SUBCOUNT+=1
    if "!SUBCOUNT!"=="1" if "!VIDEO_COUNT!"=="1" (
        for /f "usebackq delims=" %%S in ("!SUBLIST!") do set "SUBFILE=%%S"
    )
)
rem 3) 回退：视频同目录的同名 .ass / .srt
if not defined SUBFILE if exist "!VDIR!!BASE!.ass" set "SUBFILE=!VDIR!!BASE!.ass"
if not defined SUBFILE if exist "!VDIR!!BASE!.srt" set "SUBFILE=!VDIR!!BASE!.srt"
if not defined SUBFILE (
    echo  [!IDX!/!VIDEO_COUNT!] !VNAME! 跳过：找不到同名字幕（.ass/.srt）
    set /a FAILCOUNT+=1
    goto :eof
)
for %%F in ("!SUBFILE!") do set "SNAME=%%~nxF"
for /f %%i in ('powershell -NoProfile -Command "Get-Date -Format yyyyMMddHHmmss"') do set "STAMP=%%i"
set "OUTNAME=!VDIR!!BASE!_!STAMP!.mp4"

echo  [!IDX!/!VIDEO_COUNT!] !VNAME!  +  !SNAME!  输出到  !OUTNAME!
rem 记录输出目录（去重）
echo !VDIR!>> "!OUTDIRS!"

rem 时长
set "DUR=0"
for /f "delims=" %%d in ('ffprobe -v error -show_entries format^=duration -of csv^=p^=0 "!VO!" 2^>nul') do set "DUR=%%d"

rem 字幕路径：同目录用文件名；不同目录用绝对路径转义
for %%F in ("!SUBFILE!") do set "SDIR=%%~dpF"
set "SUBFILTER=!SNAME!"
if /i not "!SDIR!"=="!VDIR!" (
    set "SUBFILTER=!SUBFILE:\=/!"
    set "SUBFILTER=!SUBFILTER::=\:!"
)

set "PROG=%TEMP%\vl_prog_%RANDOM%.txt"
set "ERRLOG=%TEMP%\vl_err_%RANDOM%.txt"
del /q "!PROG!" "!ERRLOG!" 2>nul

cd /d "!VDIR!"
start "" /b cmd /c "ffmpeg -hide_banner -nostdin -y -i "!VO!" -vf "subtitles=!SUBFILTER!" -c:v hevc_nvenc -preset !PRESET! -rc vbr -cq !CQ! -b:v 0 -c:a copy -progress "!PROG!" -nostats -loglevel error "!OUTNAME!" 2>"!ERRLOG!""

echo      压制中...（Ctrl+C 中止整批；第一行进度约 1~2 秒后出现）
set "LAST_PCT=-1"
set "LASTSZ="
set "STABLE=0"
set "LOOPS=0"

:watch
powershell -NoProfile -Command "Start-Sleep -Milliseconds 500" >nul 2>nul
set /a LOOPS+=1

set "OUTMS="
set "SPEED="
if exist "!PROG!" (
    for /f "tokens=1,2 delims==" %%a in ('findstr /B "out_time_ms" "!PROG!" 2^>nul') do set "OUTMS=%%b"
    for /f "tokens=1,2 delims==" %%a in ('findstr /B "speed" "!PROG!" 2^>nul') do set "SPEED=%%b"
)
set "CURSZ=0"
if exist "!OUTNAME!" for %%F in ("!OUTNAME!") do set "CURSZ=%%~zF"

if not "!OUTMS!"=="" (
    for /f %%p in ('powershell -NoProfile -Command "try{ $u=[double]'!OUTMS!'; $d=[double]'!DUR!'*1000000; if($d -gt 0){ $p=[math]::Floor($u*100/$d); if($p -gt 100){$p=100} } else {$p=0}; $p }catch{0}"') do set "PCT=%%p"
    if not "!PCT!"=="!LAST_PCT!" (
        set "LAST_PCT=!PCT!"
        set /a BAR=PCT/4
        set "HASH="
        for /l %%b in (1,1,!BAR!) do set "HASH=!HASH!#"
        for /f %%v in ('powershell -NoProfile -Command "try{ $sz=[double]'!CURSZ!'; if($sz -gt 0){ [math]::Round($sz/1048576,1) } else { 0 } }catch{0}"') do set "SZMB=%%v"
        for /f %%e in ('powershell -NoProfile -Command "try{ $u=[double]'!OUTMS!'; $d=[double]'!DUR!'*1000000; $sp=[double]('!SPEED!' -replace 'x',''); if($u -gt 0 -and $d -gt $u -and $sp -gt 0){ [math]::Round(($d-$u)/1000000/$sp) } else { 0 } }catch{0}"') do set "EST=%%e"
        for /f %%x in ('powershell -NoProfile -Command "try{ $sz=[double]'!CURSZ!'; $p=[double]'!PCT!'; if($p -gt 0 -and $sz -gt 0){ [math]::Round(($sz/1048576)*100/$p) } else { 0 } }catch{0}"') do set "FSZ=%%x"
        echo       [!HASH!] !PCT!%%  已写 !SZMB! MB  预计 !FSZ! MB  速度 !SPEED!  剩余约 !EST! 秒
    )
)

if exist "!OUTNAME!" (
    for %%F in ("!OUTNAME!") do set "NOWSZ=%%~zF"
    if "!NOWSZ!"=="!LASTSZ!" (
        set /a STABLE+=1
        if !STABLE! GEQ 4 goto :one_done
    ) else (
        set "LASTSZ=!NOWSZ!"
        set "STABLE=0"
    )
)
if exist "!PROG!" (
    findstr /B "progress=end" "!PROG!" >nul 2>nul && goto :one_done
)
if !LOOPS! GEQ 72000 goto :one_done
goto :watch

:one_done
del /q "!PROG!" 2>nul
for /f %%t in ('powershell -NoProfile -Command "[DateTimeOffset]::Now.ToUnixTimeSeconds()"') do set "T_FILE1=%%t"
set /a T_USED=T_FILE1-T_FILE0
set /a T_M=T_USED/60
set /a T_S=T_USED%%60
if exist "!OUTNAME!" (
    set /a OKCOUNT+=1
    set "LASTOUT=!OUTNAME!"
    echo       完成: !OUTNAME!  （用时 !T_USED! 秒，约 !T_M! 分 !T_S! 秒）
) else (
    set /a FAILCOUNT+=1
    echo       失败: !VNAME!
    if exist "!ERRLOG!" type "!ERRLOG!"
)
if exist "!ERRLOG!" del /q "!ERRLOG!" 2>nul
echo.
goto :eof
