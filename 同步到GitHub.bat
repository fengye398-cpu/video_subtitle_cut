@echo off
chcp 65001 >nul
setlocal EnableExtensions
cd /d "%~dp0"

echo ============================================================
echo  SubtitleLearn - sync local changes to GitHub
echo ============================================================
echo.

git rev-parse --is-inside-work-tree >nul 2>nul
if errorlevel 1 (
    echo [ERROR] This folder is not a Git repository.
    pause
    exit /b 1
)

echo Current changes:
git status --short
echo.
echo Diff summary:
git diff --stat
echo.

set "MSG="
set /p "MSG=Commit message (Enter = Update program): "
if not defined MSG set "MSG=Update program"

set "OK="
set /p "OK=Add ALL changes above and continue? [Y/N]: "
if /I not "%OK%"=="Y" goto :cancel

git add -A
git diff --cached --quiet
if errorlevel 1 (
    echo.
    echo [COMMIT] %MSG%
    git commit -m "%MSG%"
    if errorlevel 1 goto :git_error
) else (
    echo.
    echo [INFO] No new changes to commit.
)

echo.
echo [SYNC] git pull --rebase origin main
git pull --rebase origin main
if errorlevel 1 goto :pull_error

set "HTTP_PROXY=http://127.0.0.1:7897"
set "HTTPS_PROXY=http://127.0.0.1:7897"
set "http_proxy=%HTTP_PROXY%"
set "https_proxy=%HTTPS_PROXY%"

echo.
echo [PUSH] origin main
git -c http.proxy=%HTTP_PROXY% -c https.proxy=%HTTPS_PROXY% -c http.sslBackend=openssl -c http.version=HTTP/1.1 push origin main
if errorlevel 1 goto :push_error

echo.
echo [OK] GitHub is up to date.
pause
exit /b 0

:pull_error
echo.
echo [ERROR] Pull/rebase failed. Resolve the conflict, then run this script again.
pause
exit /b 1

:push_error
echo.
echo [ERROR] Push failed. Check the proxy node/network, then run this script again.
pause
exit /b 1

:git_error
echo.
echo [ERROR] Git commit failed.
pause
exit /b 1

:cancel
echo.
echo Cancelled. Nothing was added or committed.
pause
exit /b 0
