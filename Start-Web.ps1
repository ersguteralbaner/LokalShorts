param([switch]$Lan)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
. "$PSScriptRoot\Windows-Tools.ps1"
try {
    Refresh-WebPath
    $python = Get-WebVenvPython
    Add-WebRuntimePath
    # Fail early with a targeted repair rather than after downloading a video.
    $ErrorActionPreference = 'Continue'
    & $python -c "from importlib.metadata import version; assert version('av') == '18.1.0'" 2>$null
    $audioOK = $LASTEXITCODE -eq 0
    $ErrorActionPreference = 'Stop'
    if (-not $audioOK) { throw 'PyAV fehlt oder ist inkompatibel. Bitte Repair-Whisper.cmd ausfuehren.' }
    Invoke-WebChecked $python @('-m','scripts.ensure_speaker_dependencies') 'TalkNet-Audiopruefung und automatische Reparatur'
    if (-not (Test-Path -LiteralPath 'ui\webdist\index.html')) { throw 'Web-Frontend fehlt. Bitte Setup.cmd ausfuehren.' }
    $arguments = @('start_web.py')
    if ($Lan) { $arguments += '--lan' }
    Invoke-WebChecked $python $arguments 'Webserver'
    exit 0
} catch {
    Write-Host "FEHLER: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
