param(
    [Parameter(Mandatory)][string]$Source,
    [Parameter(Mandatory)][string]$WorkDirectory,
    [string]$WorkspaceRoot,
    [string]$InputsManifest,
    [string]$JobManifest,
    [string[]]$ExtraInputs,
    [string[]]$UnreadScope
)
$ErrorActionPreference = 'Stop'
$skillRoot = Split-Path -Parent $PSScriptRoot
$machine = Join-Path $skillRoot 'host/machine.json'
if ($WorkspaceRoot) { $machine = Join-Path $WorkspaceRoot 'host/machine.json' }
$python = 'python'
if (Test-Path -LiteralPath $machine -PathType Leaf) {
    $python = (Get-Content -LiteralPath $machine -Raw -Encoding UTF8 | ConvertFrom-Json).python
}
$intakeScript = Join-Path $skillRoot 'native/plan_source_intake.py'
$argsList = @('-B', '-X', 'utf8', $intakeScript, '--source', $Source, '--output-dir', $WorkDirectory)
if ($WorkspaceRoot) { $argsList += @('--workspace-root', $WorkspaceRoot) }
if ($InputsManifest) { $argsList += @('--inputs-manifest', $InputsManifest) }
if ($JobManifest) { $argsList += @('--job-manifest', $JobManifest) }

$cleanExtras = @()
if ($null -ne $ExtraInputs) {
    foreach ($item in $ExtraInputs) {
        if ($null -ne $item -and $item.Trim().Length -gt 0) { $cleanExtras += $item }
    }
}
$cleanUnread = @()
if ($null -ne $UnreadScope) {
    foreach ($item in $UnreadScope) {
        if ($null -ne $item -and $item.Trim().Length -gt 0) { $cleanUnread += $item }
    }
}

$overlayPath = $null
try {
    if ($cleanExtras.Count -gt 0 -or $cleanUnread.Count -gt 0) {
        $overlayPath = Join-Path ([System.IO.Path]::GetTempPath()) ("plan-intake-overlay-" + [guid]::NewGuid().ToString('N') + ".json")
        $overlayJson = @{ extraInputs = $cleanExtras; unreadScope = $cleanUnread } | ConvertTo-Json -Depth 4
        [System.IO.File]::WriteAllText($overlayPath, $overlayJson, [System.Text.UTF8Encoding]::new($false))
        $argsList += @('--cli-overlay', $overlayPath)
    }
    & $python @argsList
    $rc = $LASTEXITCODE
} finally {
    if ($overlayPath -and (Test-Path -LiteralPath $overlayPath -PathType Leaf)) {
        Remove-Item -LiteralPath $overlayPath -Force -ErrorAction SilentlyContinue
    }
}
exit $rc
