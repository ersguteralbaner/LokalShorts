$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
try {
    $shortExample = Join-Path $env:USERPROFILE 'LokalShorts-041'
    if ($PSScriptRoot -match '[\\/][^\\/]+\.zip(?:\.[^\\/]+)?[\\/]') {
        throw "Setup wurde aus einer ZIP-Vorschau gestartet. Das komplette ZIP zuerst nach '$shortExample' entpacken und Setup.cmd dort ausfuehren."
    }
    . "$PSScriptRoot\Windows-Tools.ps1"
    $pipCheckPath = Join-Path $PSScriptRoot '.venv\Lib\site-packages\pkg_resources\tests\data\my-test-package_unpacked-egg\my_test_package-1.0-py3.7.egg'
    if ($pipCheckPath.Length -ge 260) {
        Write-Warning "Der Installationspfad kann fuer Python-Abhaengigkeiten zu lang sein. Bei WinError 206 das ZIP z. B. nach '$shortExample' entpacken."
    }
    Refresh-WebPath
    $venv = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $venv)) {
        if (Test-Path -LiteralPath (Join-Path $PSScriptRoot '.venv')) {
            throw 'Eine unvollstaendige .venv ist vorhanden. Nur diesen Ordner umbenennen und Setup erneut starten.'
        }
        $base = Find-WebPython
        Write-Host "Python gefunden: $base"
        Invoke-WebChecked $base @('-m','venv','.venv') 'Erstellen der lokalen Python-Umgebung'
    }
    $python = Get-WebVenvPython
    Write-Host "Eigene Python-Umgebung: $python"
    Add-WebRuntimePath
    $node = Get-Command node.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    $npm = Get-Command npm.cmd -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $node -or -not $npm) { throw 'Node.js 22 LTS/npm fehlt. Node.js von nodejs.org installieren und Setup erneut starten.' }
    Invoke-WebChecked $node.Source @('-e',"if (+process.versions.node.split('.')[0] < 22) process.exit(1)") 'Node.js-Version (mindestens 22)'
    Invoke-WebChecked $python @('-m','pip','install','--upgrade','pip') 'pip-Update'
    # Use the original Kitty CUDA build. No Python packages in another app are modified.
    $ErrorActionPreference = 'Continue'
    & $python -c 'import torch; assert torch.version.cuda is not None' 2>$null
    $torchOK = $LASTEXITCODE -eq 0
    $ErrorActionPreference = 'Stop'
    if (-not $torchOK) {
        Invoke-WebChecked $python @('-m','pip','uninstall','-y','torch','torchvision') 'PyTorch-Vorbereitung'
        Invoke-WebChecked $python @('-m','pip','install','torch','torchvision','--index-url','https://download.pytorch.org/whl/cu130') 'PyTorch-CUDA'
    }
    Invoke-WebChecked $python @('-m','pip','install','-r','requirements.txt','streamlink','nvidia-cudnn-cu12>=9,<10') 'Python-Abhaengigkeiten'
    Invoke-WebChecked $python @('scripts\check_whisper_audio.py') 'Whisper-Audiotest'
    Invoke-WebChecked $python @('-m','scripts.ensure_speaker_dependencies') 'TalkNet-Audiopruefung und automatische Reparatur'
    # Some wheels share cv2. Detect a broken or multiply installed module before running the app.
    $ErrorActionPreference = 'Continue'
    & $python -c "import cv2,importlib.metadata as m; assert hasattr(cv2,'CascadeClassifier') and sum(d.metadata['Name'].lower() in ('opencv-python','opencv-python-headless','opencv-contrib-python','opencv-contrib-python-headless') for d in m.distributions()) == 1" 2>$null
    $cvOK = $LASTEXITCODE -eq 0
    $ErrorActionPreference = 'Stop'
    if (-not $cvOK) {
        Invoke-WebChecked $python @('-m','pip','uninstall','-y','opencv-python','opencv-python-headless','opencv-contrib-python','opencv-contrib-python-headless') 'OpenCV-Bereinigung'
        Invoke-WebChecked $python @('-m','pip','install','opencv-python>=4.14.0.94,<5') 'OpenCV-Reparatur'
    }
    Invoke-WebChecked $python @('-c',"import cv2; assert hasattr(cv2,'CascadeClassifier'); print('OpenCV:',cv2.__version__)") 'OpenCV-Pruefung'
    if (-not (Get-Command ffmpeg.exe -CommandType Application -ErrorAction SilentlyContinue) -or -not (Get-Command ffprobe.exe -CommandType Application -ErrorAction SilentlyContinue)) {
        Invoke-WebChecked $python @('scripts\fetch_ffmpeg.py') 'FFmpeg'
    }
    foreach ($script in @('fetch_quickjs.py','fetch_asd_model.py','fetch_panns.py','fetch_voice_model.py','fetch_basketball_model.py')) {
        & $python "scripts\$script"
        if ($LASTEXITCODE -ne 0) { Write-Warning "Optionales Modell/Tool $script konnte nicht geladen werden. Spaeter erneut ausfuehrbar." }
    }
    if (-not (Get-Command ollama.exe -CommandType Application -ErrorAction SilentlyContinue)) { Write-Warning 'Ollama fehlt im PATH. Fuer lokale KI-Modelle Ollama separat installieren/starten. Keine Kitty-App erforderlich.' }
    Set-Location -LiteralPath (Join-Path $PSScriptRoot 'ui')
    $env:ELECTRON_SKIP_BINARY_DOWNLOAD = '1'
    Invoke-WebChecked $npm.Source @('ci','--no-audit','--no-fund') 'npm-Abhaengigkeiten'
    Invoke-WebChecked $npm.Source @('run','typecheck:web') 'TypeScript-Pruefung'
    Invoke-WebChecked $npm.Source @('run','build:web') 'React-Web-Build'
    if (-not (Test-Path -LiteralPath 'webdist\index.html')) { throw 'Web-Build fehlt.' }
    Write-Host 'Setup erfolgreich. Jetzt Start.cmd ausfuehren.'
    exit 0
} catch {
    Write-Host "FEHLER: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
