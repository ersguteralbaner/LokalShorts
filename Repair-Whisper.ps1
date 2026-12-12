$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
. "$PSScriptRoot\Windows-Tools.ps1"
try {
    Refresh-WebPath
    $python = Get-WebVenvPython
    Add-WebRuntimePath
    # Replace only PyAV; do not reinstall torch, models or other packages.
    Invoke-WebChecked $python @('-m','pip','install','--only-binary=:all:','--no-deps','av==18.1.0') 'PyAV-Reparatur'
    Invoke-WebChecked $python @('scripts\check_whisper_audio.py') 'Whisper-Audiotest'
    Write-Host 'Reparatur erfolgreich. Jetzt Start.cmd oder Start-LAN.cmd ausfuehren.'
    exit 0
} catch {
    Write-Host "FEHLER: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
