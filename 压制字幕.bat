@echo off
setlocal enabledelayedexpansion

rem ============================================================
rem  ��Ļѹ��.bat  ���� ������
rem  �÷����� ��Ƶ / ��Ļ / �����ļ��� һ���ϵ����ļ���
rem  Ĭ�ϣ�preset p4��CQ 29��hevc_nvenc������Ƶ����ĻͬĿ¼ͬ���Զ����
rem  ���к��ѯ�� CQ �� preset��ֱ�ӻس�=Ĭ�� CQ29 / p4��
rem  CQ 1~51��ԽС����Խ�ߣ���preset p1~p7��p1 ��죬p7 ������
rem  �����ԭ�ļ���_������ʱ����.mp4������ƵͬĿ¼��
rem  ��ɺ��Զ������Ŀ¼
rem ============================================================

if "%~1"=="" goto usage
if /i "%~1"=="-h" goto usage
if /i "%~1"=="--help" goto usage
goto start

:usage
echo.
echo  ��� ��Ƶ / ��Ļ / �ļ��� һ���ϵ����ļ���
echo  �����ֱ�ӻس������� 1 = Ĭ�ϲ���(CQ29/p4)������ 2 = �Զ������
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

rem ============ ��һ�飺�ռ����루-cq/-preset ��ѡ��û�����Ժ��ʣ� ============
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

rem ============ ��֧��Ĭ�ϲ������س�һ�¾��ߣ� / �Զ�������������س����Σ� ============
:ask
echo.
echo  ==============================================
echo   1  = Ĭ�ϲ�����CQ 29, preset p4��
echo   2  = �Զ���������Լ��� CQ �� preset��
echo  ==============================================
set "sel="
set /p "sel=��ѡ�� [Ĭ��/�Զ���]: "
set "sel=!sel: =!"
if "!sel!"=="2" goto custom
rem �����κ����루���ջس�������Ĭ�ϲ���
set "CQ=29"
set "PRESET=p4"
echo  ʹ��Ĭ�ϲ��� CQ=29 preset=p4
goto :param_done

:custom
rem �Զ��壺�����������룬��һ�� CQ���ڶ��� preset����=Ĭ��
set "CQ="
set /p "CQ=���� CQ (1~51��ԽСԽ������Ĭ�� 29��ֱ�ӻس�): "
set "CQ=!CQ: =!"
set "PRESET="
set /p "PRESET=���� preset (p1 ���~p7 ������Ĭ�� p4��ֱ�ӻس�): "
set "PRESET=!PRESET: =!"
if "!CQ!"=="" set "CQ=29"
if "!PRESET!"=="" set "PRESET=p4"

:param_done
rem ---- �Ƿ�/��ֵ���ף�CQ ������ 1~51��preset ������ p1~p7 ----
set "CQOK=0"
for /l %%c in (1,1,51) do if "!CQ!"=="%%c" set "CQOK=1"
if not "!CQOK!"=="1" set "CQ=29"
set "POK=0"
for %%p in (p1 p2 p3 p4 p5 p6 p7) do if /i "!PRESET!"=="%%p" set "POK=1"
if not "!POK!"=="1" set "PRESET=p4"
echo.
echo  ʹ�� CQ=!CQ!  preset=!PRESET!
goto pass2
rem ============ �ڶ��飺չ�����루�ļ� / �ļ��У�����Ƶ�嵥 ============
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
echo  �ҵ� !VIDEO_COUNT! ����Ƶ����ʼ����ѹ�ƣ�CQ=!CQ!, preset=!PRESET!��
echo.

rem ============ �����Ƶѹ�� ============
for /f "usebackq delims=" %%V in ("!VIDEOLIST!") do call :process_one "%%V"

echo.
echo  ==========================================
echo   ��ɣ��ɹ� !OKCOUNT! ����ʧ�� !FAILCOUNT! ��
for /f %%t in ('powershell -NoProfile -Command "[DateTimeOffset]::Now.ToUnixTimeSeconds()"') do set "T_ALL1=%%t"
set /a T_USED=T_ALL1-T_ALL0
set /a T_M=T_USED/60
set /a T_S=!T_USED!%%60
echo   �ܺ�ʱ��!T_USED! �루Լ !T_M! �� !T_S! �룩
echo  ==========================================
echo.
rem ---- ��������ֻѹ 1 ������ѡ������ļ���������ֻ��һ�����Ŀ¼ ----
if "!OKCOUNT!"=="1" if "!VIDEO_COUNT!"=="1" (
    if exist "!LASTOUT!" (
        echo  ��ѡ������ļ�: !LASTOUT!
        start "" explorer /select,"!LASTOUT!"
        goto :done_open
    )
)
rem ������ȥ�غ�ֻ�򿪵�һ��Ŀ¼�����⿪������ڣ�����Ŀ¼����ʾ����
if exist "!OUTDIRS!" (
    set "FIRSTDIR="
    for /f "usebackq delims=" %%D in ("!OUTDIRS!") do (
        if not defined FIRSTDIR set "FIRSTDIR=%%D"
    )
    if defined FIRSTDIR if exist "!FIRSTDIR!" (
        echo  �����Ŀ¼: !FIRSTDIR!
        start "" explorer "!FIRSTDIR!"
    )
    rem �г��������Ŀ¼��ȥ�أ�
    echo  ����ļ�����Ŀ¼��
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
set /p "WAIT=�밴�س����رմ���. . ."
exit /b 0

:novideo
echo  [����] û���ҵ���Ƶ�ļ��������ļ��л� .mp4/.mkv/.mov/.m4v/.ts��
del /q "!LIST!" "!VIDEOLIST!" "!OUTDIRS!" "!SUBLIST!" 2>nul
endlocal
pause
exit /b 1

rem ============ չ��һ��������ļ� or �ļ��У� ============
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
rem ������ѹ�õ������ԭ�ļ���_14λ����.mp4��
echo "!fn!" | findstr /R /C:"_[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]\.mp4$" >nul 2>nul
if errorlevel 1 echo !vf!>> "!VIDEOLIST!"
goto :eof

rem ============ ����������Ƶ ============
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
rem 1) ���ȣ��������Ļ����ͬĿ¼ + ͬ������ȥ����չ������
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
rem 2) �������Ļֻ��һ�������ܽ�ʲô���֣��� ������
if not defined SUBFILE (
    set "SUBCOUNT=0"
    if exist "!SUBLIST!" for /f "usebackq delims=" %%S in ("!SUBLIST!") do set /a SUBCOUNT+=1
    if "!SUBCOUNT!"=="1" if "!VIDEO_COUNT!"=="1" (
        for /f "usebackq delims=" %%S in ("!SUBLIST!") do set "SUBFILE=%%S"
    )
)
rem 3) ���ˣ���ƵͬĿ¼��ͬ�� .ass / .srt
if not defined SUBFILE if exist "!VDIR!!BASE!.ass" set "SUBFILE=!VDIR!!BASE!.ass"
if not defined SUBFILE if exist "!VDIR!!BASE!.srt" set "SUBFILE=!VDIR!!BASE!.srt"
if not defined SUBFILE (
    echo  [!IDX!/!VIDEO_COUNT!] !VNAME! �������Ҳ���ͬ����Ļ��.ass/.srt��
    set /a FAILCOUNT+=1
    goto :eof
)
for %%F in ("!SUBFILE!") do set "SNAME=%%~nxF"
for /f %%i in ('powershell -NoProfile -Command "Get-Date -Format yyyyMMddHHmmss"') do set "STAMP=%%i"
set "OUTNAME=!VDIR!!BASE!_!STAMP!.mp4"

echo  [!IDX!/!VIDEO_COUNT!] !VNAME!  +  !SNAME!  �����  !OUTNAME!
rem ��¼���Ŀ¼��ȥ�أ�
echo !VDIR!>> "!OUTDIRS!"

rem ʱ��
set "DUR=0"
for /f "delims=" %%d in ('ffprobe -v error -show_entries format^=duration -of csv^=p^=0 "!VO!" 2^>nul') do set "DUR=%%d"

rem ��Ļ·����ͬĿ¼���ļ�������ͬĿ¼�þ���·��ת��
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

echo      ѹ����...��Ctrl+C ��ֹ��������һ�н���Լ 1~2 �����֣�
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
        echo       [!HASH!] !PCT!%%  ��д !SZMB! MB  Ԥ�� !FSZ! MB  �ٶ� !SPEED!  ʣ��Լ !EST! ��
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
    echo       ���: !OUTNAME!  ����ʱ !T_USED! �룬Լ !T_M! �� !T_S! �룩
) else (
    set /a FAILCOUNT+=1
    echo       ʧ��: !VNAME!
    if exist "!ERRLOG!" type "!ERRLOG!"
)
if exist "!ERRLOG!" del /q "!ERRLOG!" 2>nul
echo.
goto :eof
