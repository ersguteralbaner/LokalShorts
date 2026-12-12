@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
if not exist ".venv\Scripts\python.exe" (
  echo Lokale Python-Umgebung fehlt. Bitte Setup.cmd ausfuehren.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m scripts.ensure_speaker_dependencies
set "result=%ERRORLEVEL%"
if "%result%"=="0" (
  echo TalkNet-Audiobibliotheken bereit. App neu starten.
) else (
  echo Fehler. Details stehen oben.
)
pause
exit /b %result%
