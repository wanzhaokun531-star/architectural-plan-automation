param(
    [Parameter(Mandatory)][string]$Source,
    [Parameter(Mandatory)][string]$WorkDirectory,
    [string]$WorkspaceRoot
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
& $python @argsList
exit $LASTEXITCODE
