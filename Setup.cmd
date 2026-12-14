@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
if not exist "%~dp0requirements.txt" (
    echo Das komplette ZIP zuerst entpacken, zum Beispiel nach "%USERPROFILE%\LokalShorts-041".
    echo Danach Setup.cmd aus dem entpackten Ordner starten.
    pause
    exit /b 1
)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Setup.ps1"
set "result=%ERRORLEVEL%"
if not "%result%"=="0" echo Fehler. Details stehen oben.
pause
exit /b %result%
