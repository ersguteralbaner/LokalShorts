@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Benchmark-Gaming.ps1"
if errorlevel 1 echo Benchmark fehlgeschlagen. Details stehen oben.
pause
