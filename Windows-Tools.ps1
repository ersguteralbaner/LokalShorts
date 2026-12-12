# Shared by setup and launch. No installed Clips Kitty application is used.
function Refresh-WebPath {
    $paths = @($env:Path, [Environment]::GetEnvironmentVariable('Path','Machine'), [Environment]::GetEnvironmentVariable('Path','User'))
    $paths += @("$env:LOCALAPPDATA\Microsoft\WinGet\Links", "$env:LOCALAPPDATA\Programs\Ollama", "$env:LOCALAPPDATA\Programs\Python\Python312", "$env:LOCALAPPDATA\Programs\Python\Python311", "$env:ProgramFiles\nodejs", "$env:LOCALAPPDATA\Programs\nodejs")
    $env:Path = (($paths -split ';') | Where-Object { $_ } | Select-Object -Unique) -join ';'
}

function Test-RealPython([string]$Exe, [string[]]$PrefixArgs = @()) {
    if (-not $Exe -or -not (Test-Path -LiteralPath $Exe -PathType Leaf)) { return }
    if ($Exe -match '(?i)[\\/]Microsoft[\\/]WindowsApps[\\/]') { return }
    # The Store alias can appear in `where python`, but cannot execute this check.
    $oldPreference = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        $result = & $Exe @PrefixArgs -I -c "import sys,struct; assert sys.version_info[:2] in ((3,11),(3,12)) and struct.calcsize('P')==8; print(sys.executable)" 2>$null
        if ($LASTEXITCODE -eq 0 -and $result) {
            $actual = [string]($result | Select-Object -Last 1)
            if ((Test-Path -LiteralPath $actual -PathType Leaf) -and $actual -notmatch '(?i)[\\/]Microsoft[\\/]WindowsApps[\\/]') { return $actual }
        }
    } catch { } finally { $ErrorActionPreference = $oldPreference }
}

function Find-WebPython {
    if ($env:LOKALSHORTS_PYTHON) {
        $found = Test-RealPython $env:LOKALSHORTS_PYTHON
        if ($found) { return $found }
        throw 'LOKALSHORTS_PYTHON verweist nicht auf eine funktionierende 64-Bit-Python-3.11/3.12-Installation.'
    }
    foreach ($version in @('312','311')) {
        foreach ($candidate in @("$env:LOCALAPPDATA\Programs\Python\Python$version\python.exe", "$env:ProgramFiles\Python$version\python.exe", "$env:SystemDrive\Python$version\python.exe")) {
            $found = Test-RealPython $candidate
            if ($found) { return $found }
        }
    }
    foreach ($launcher in @(Get-Command py.exe -CommandType Application -All -ErrorAction SilentlyContinue)) {
        foreach ($version in @('-3.12','-3.11')) {
            $found = Test-RealPython $launcher.Source @($version)
            if ($found) { return $found }
        }
    }
    foreach ($version in @('3.12','3.11')) {
        foreach ($hive in @('HKCU:','HKLM:')) {
            $key = Get-Item -LiteralPath "$hive\Software\Python\PythonCore\$version\InstallPath" -ErrorAction SilentlyContinue
            if ($key) {
                $candidate = $key.GetValue('ExecutablePath')
                if (-not $candidate -and $key.GetValue('')) { $candidate = Join-Path ($key.GetValue('')) 'python.exe' }
                $found = Test-RealPython $candidate
                if ($found) { return $found }
            }
        }
    }
    foreach ($cmd in @(Get-Command python.exe -CommandType Application -All -ErrorAction SilentlyContinue)) {
        $found = Test-RealPython $cmd.Source
        if ($found) { return $found }
    }
    throw 'Keine echte 64-Bit-Python-3.11/3.12-Installation gefunden. Python 3.12 von python.org installieren (nicht den Store-Platzhalter) oder LOKALSHORTS_PYTHON auf python.exe setzen.'
}

function Invoke-WebChecked([string]$Exe, [string[]]$Arguments, [string]$Label) {
    $oldPreference = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        & $Exe @Arguments
        $code = $LASTEXITCODE
    } finally { $ErrorActionPreference = $oldPreference }
    if ($code -ne 0) { throw "$Label fehlgeschlagen (Exitcode $code)." }
}

function Get-WebVenvPython {
    $exe = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
    $found = Test-RealPython $exe
    if ($found -and (Test-Path -LiteralPath (Join-Path $PSScriptRoot '.venv\pyvenv.cfg')) -and ([IO.Path]::GetFullPath($found) -eq [IO.Path]::GetFullPath($exe))) { return $found }
    throw 'Lokale .venv fehlt oder ist unbrauchbar. Setup.cmd ausfuehren. Bei einer defekten .venv nur diesen Ordner umbenennen und Setup wiederholen.'
}

function Add-WebRuntimePath {
    $bins = @("$PSScriptRoot\.venv\Scripts", "$PSScriptRoot\vendor\ffmpeg", "$PSScriptRoot\vendor\quickjs")
    $nvidia = Join-Path $PSScriptRoot '.venv\Lib\site-packages\nvidia'
    if (Test-Path -LiteralPath $nvidia) {
        $bins += @(Get-ChildItem -LiteralPath $nvidia -Directory -ErrorAction SilentlyContinue | ForEach-Object { Join-Path $_.FullName 'bin' })
    }
    $env:Path = ((@($bins | Where-Object { Test-Path -LiteralPath $_ -PathType Container }) + @($env:Path)) -join ';')
}
