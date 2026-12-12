$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
. "$PSScriptRoot\Windows-Tools.ps1"
try {
    Refresh-WebPath
    $python = Get-WebVenvPython
    Add-WebRuntimePath
    Add-Type -AssemblyName System.Windows.Forms
    $dialog = New-Object System.Windows.Forms.OpenFileDialog
    $dialog.Title = 'Quellvideo fuer Gaming-Benchmark auswaehlen'
    $dialog.Filter = 'Videos|*.mp4;*.mkv;*.ts;*.webm;*.mov|Alle Dateien|*.*'
    if ($dialog.ShowDialog() -ne [System.Windows.Forms.DialogResult]::OK) { exit 0 }
    $source = $dialog.FileName
    $dialog.Dispose()
    Write-Host 'Vergleich der identischen Gaming-Komposition mit 3, 4, 5 und 6 Workern. CPU-Filter und CUDA. Keine Aenderung an Einstellungen oder Quelldatei.'
    Write-Host 'Fuer vergleichbare Werte vorher andere Renderauftraege beenden.'
    Invoke-WebChecked $python @('-m','scripts.benchmark_gaming',$source,'--compare-cpu') 'Gaming-Benchmark'
    exit 0
} catch {
    Write-Host "FEHLER: $($_.Exception.Message)" -ForegroundColor Red
    exit 1
}
