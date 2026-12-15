@echo off
chcp 65001 >nul
setlocal EnableExtensions

set "PORT=%~1"
if "%PORT%"=="" set "PORT=9222"

set "PROFILE_DIR=%~dp0chrome_profile"
if not exist "%PROFILE_DIR%" mkdir "%PROFILE_DIR%"

set "BROWSER_EXE="
for %%P in (
    "%ProgramFiles%\Google\Chrome\Application\chrome.exe"
    "%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"
    "%LocalAppData%\Google\Chrome\Application\chrome.exe"
    "%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"
    "%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"
    "%LocalAppData%\Microsoft\Edge\Application\msedge.exe"
) do (
    if exist "%%~P" (
        set "BROWSER_EXE=%%~P"
        goto :found
    )
)

echo [ERROR] ไม่พบ Google Chrome หรือ Microsoft Edge ในตำแหน่งมาตรฐานของ Windows
echo กรุณาเปิด Chrome/Edge ด้วยตนเองโดยเพิ่มพารามิเตอร์:
echo   --remote-debugging-port=%PORT% --user-data-dir="%PROFILE_DIR%"
pause
exit /b 1

:found
echo กำลังเปิด "%BROWSER_EXE%" ที่พอร์ต %PORT% ...
start "" "%BROWSER_EXE%" --remote-debugging-port=%PORT% --user-data-dir="%PROFILE_DIR%" --no-first-run --no-default-browser-check --disable-background-timer-throttling --disable-backgrounding-occluded-windows --disable-renderer-backgrounding --disable-features=CalculateNativeWinOcclusion
exit /b 0
