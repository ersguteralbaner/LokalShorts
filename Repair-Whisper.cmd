@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Repair-Whisper.ps1"
set "result=%ERRORLEVEL%"
if not "%result%"=="0" echo Fehler. Details stehen oben.
pause
exit /b %result%
