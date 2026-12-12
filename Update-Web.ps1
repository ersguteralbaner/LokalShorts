$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
. "$PSScriptRoot\Windows-Tools.ps1"
try {
    Refresh-WebPath
    $python = Get-WebVenvPython
    Add-WebRuntimePath
    Invoke-WebChecked $python @('-m','scripts.check_web_release') 'Versionspruefung'
    Invoke-WebChecked $python @('-m','scripts.check_web_render') 'FFmpeg-Schnitttest'
    # Repair the installed dependency in this app only, then test decoding.
    Invoke-WebChecked $python @('-m','pip','install','--only-binary=:all:','--no-deps','av==18.1.0') 'PyAV-Reparatur'
    Invoke-WebChecked $python @('scripts\check_whisper_audio.py') 'Whisper-Audiotest'
    Invoke-WebChecked $python @('-m','scripts.ensure_speaker_dependencies') 'TalkNet-Audiopruefung und automatische Reparatur'
    $npm = Get-Command npm.cmd -CommandType Application -ErrorAction SilentlyContinue
    if (-not $npm) { throw 'npm fehlt. Node.js 22 LTS installieren.' }
    Set-Location -LiteralPath (Join-Path $PSScriptRoot 'ui')
    $env:ELECTRON_SKIP_BINARY_DOWNLOAD = '1'
    if (-not (Test-Path -LiteralPath 'node_modules\.bin\vite.cmd') -or -not (Test-Path -LiteralPath 'node_modules\.bin\tsc.cmd')) {
        Invoke-WebChecked $npm.Source @('ci','--no-audit','--no-fund') 'npm-Abhaengigkeiten'
    }
    Invoke-WebChecked $npm.Source @('run','typecheck:web') 'TypeScript-Pruefung'
    Invoke-WebChecked $npm.Source @('run','build:web') 'React-Web-Build'
    if (-not (Test-Path -LiteralPath 'webdist\index.html')) { throw 'Web-Build fehlt.' }
    # Remove the obsolete setting without replacing any user preferences.
    $settings = Join-Path $PSScriptRoot 'config\settings.yaml'
    if (Test-Path -LiteralPath $settings) {
        $before = [System.IO.File]::ReadAllText($settings)
        $after = [regex]::Replace($before, '(?m)^  outro:[^\r\n]*(?:\r?\n|$)', '')
        if ($after -ne $before) { [System.IO.File]::WriteAllText($settings, $after, [System.Text.UTF8Encoding]::new($false)) }
    }
    $oldOutro = Join-Path $PSScriptRoot 'assets\outro'
    if (Test-Path -LiteralPath $oldOutro) { Remove-Item -LiteralPath $oldOutro -Recurse -Force }
    Write-Host 'Update erfolgreich. Jetzt Start.cmd oder Start-LAN.cmd ausfuehren.'
    exit 0
} catch {
    Write-Host "FEHLER: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
