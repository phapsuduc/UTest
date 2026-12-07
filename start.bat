@echo off
rem Double-click to start UTest. Options are passed on to run.ps1, e.g.: start.bat -Port 8010 -LocalOnly
rem ExecutionPolicy Bypass applies to this one PowerShell process only.
setlocal
chcp 65001 >nul
title UTest
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0run.ps1" -OpenBrowser %*
set "UTEST_EXIT=%ERRORLEVEL%"
if not "%UTEST_EXIT%"=="0" (
    echo.
    echo UTest khong khoi dong duoc hoac da dung ^(ma %UTEST_EXIT%^). Doc thong bao phia tren.
    pause
)
exit /b %UTEST_EXIT%
