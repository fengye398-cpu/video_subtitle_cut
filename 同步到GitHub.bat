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

for /f "delims=" %%B in ('git branch --show-current') do set "BRANCH=%%B"
if /I not "%BRANCH%"=="main" (
    echo [ERROR] Current branch is "%BRANCH%". Please switch to main first.
    pause
    exit /b 1
)

git lfs install --local >nul 2>nul
if errorlevel 1 (
    echo [WARN] Git LFS initialization failed. Check that git-lfs is installed.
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

set "HTTP_PROXY=http://127.0.0.1:7897"
set "HTTPS_PROXY=http://127.0.0.1:7897"
set "http_proxy=%HTTP_PROXY%"
set "https_proxy=%HTTPS_PROXY%"

echo.
echo [SYNC] Fetching origin main
git -c http.proxy=%HTTP_PROXY% -c https.proxy=%HTTPS_PROXY% -c http.sslBackend=openssl -c http.version=HTTP/1.1 fetch origin main
if errorlevel 1 goto :fetch_error

git merge-base --is-ancestor FETCH_HEAD HEAD
if not errorlevel 1 goto :push_normal

git merge-base --is-ancestor HEAD FETCH_HEAD
if not errorlevel 1 goto :pull_then_push

echo.
echo [WARN] Remote main and local main have different histories.
echo This local repository is the primary version and is intended to replace
echo the old public history. The next push will overwrite remote main.
set "OVERWRITE="
set /p "OVERWRITE=Type OVERWRITE to replace GitHub main: "
if /I not "%OVERWRITE%"=="OVERWRITE" goto :cancel

set "REMOTE_SHA="
for /f "delims=" %%S in ('git rev-parse FETCH_HEAD') do set "REMOTE_SHA=%%S"
if not defined REMOTE_SHA goto :force_error

echo.
echo [FORCE] origin main
git -c http.proxy=%HTTP_PROXY% -c https.proxy=%HTTPS_PROXY% -c http.sslBackend=openssl -c http.version=HTTP/1.1 push --force-with-lease=main:%REMOTE_SHA% origin main
if errorlevel 1 goto :force_error
goto :done

:pull_then_push
echo.
echo [SYNC] Remote main has new commits; rebasing local main
git pull --rebase origin main
if errorlevel 1 goto :pull_error

:push_normal
echo.
echo [PUSH] origin main
git -c http.proxy=%HTTP_PROXY% -c https.proxy=%HTTPS_PROXY% -c http.sslBackend=openssl -c http.version=HTTP/1.1 push origin main
if errorlevel 1 goto :push_error
goto :done

:done
echo.
echo [OK] GitHub is up to date.
pause
exit /b 0

:fetch_error
echo.
echo [ERROR] Could not fetch origin main. Check the network/proxy.
pause
exit /b 1

:pull_error
echo.
echo [ERROR] Pull/rebase failed. Resolve the conflict, then run this script again.
pause
exit /b 1

:force_error
echo.
echo [ERROR] Force push failed. The remote may have changed; try again.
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
echo Cancelled. Nothing was added, committed, or pushed.
pause
exit /b 0
