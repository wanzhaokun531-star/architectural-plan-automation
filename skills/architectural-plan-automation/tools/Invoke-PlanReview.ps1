param(
    [Parameter(Mandatory)][string]$Source,
    [Parameter(Mandatory)][string]$Drawing,
    [Parameter(Mandatory)][string]$Basis,
    [Parameter(Mandatory)][string]$WorkDirectory,
    [string]$WorkspaceRoot,
    [string[]]$Layouts,
    [switch]$Repair,
    [switch]$Final,
    [switch]$AcPlotCheck
)
$ErrorActionPreference='Stop'
function Get-PlanFileSha256([string]$Path) {
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        $fs = [System.IO.File]::OpenRead($Path)
        try { return ([System.BitConverter]::ToString($sha.ComputeHash($fs)) -replace '-', '').ToUpperInvariant() }
        finally { $fs.Dispose() }
    } finally { $sha.Dispose() }
}
$skill=Split-Path $PSScriptRoot -Parent
if (!$WorkspaceRoot) { $WorkspaceRoot=$skill }
$machine=Join-Path $WorkspaceRoot 'host/machine.json'
$py=(Get-Content -LiteralPath $machine -Raw -Encoding utf8 | ConvertFrom-Json).python
$dir=New-Item -ItemType Directory -Force -Path $WorkDirectory
$lock=Join-Path $dir.FullName ('release-'+[guid]::NewGuid().ToString('N')+'.json')
$identity=Join-Path $skill 'native/plan_runtime_identity.py'
& $py -B -X utf8 $identity begin --root $skill --source $Source --lock $lock --mode audit --machine $machine
if ($LASTEXITCODE -ne 0) { throw '复核作业版本预检失败' }
$old=$env:PLAN_DRAW_RELEASE_LOCK
$oldHash=$env:PLAN_DRAW_RELEASE_SHA
try {
    $env:PLAN_DRAW_RELEASE_LOCK=$lock
    $env:PLAN_DRAW_RELEASE_SHA=(Get-PlanFileSha256 $lock)
    $argsList=@('-B','-X','utf8',(Join-Path $skill 'native/plan_job_review.py'),$Source,$Drawing,$Basis,(Join-Path $dir.FullName ('audit-'+[guid]::NewGuid().ToString('N'))),$WorkspaceRoot)
    if ($Repair) { $argsList+='--repair' }
    if ($Final) { $argsList+='--final' }
    if ($AcPlotCheck) { $argsList+='--ac-plot-check' }
    foreach ($layout in $Layouts) { $argsList+=@('--layout',$layout) }
    & $py @argsList
    $rc=$LASTEXITCODE
    & $py -B -X utf8 $identity verify --root $skill --lock $lock
    if ($LASTEXITCODE -ne 0) { throw '最终复核版本不匹配' }
    if ($rc -ne 0) { throw "独立复核报告有未通过项 $WorkDirectory" }
} finally { $env:PLAN_DRAW_RELEASE_LOCK=$old; $env:PLAN_DRAW_RELEASE_SHA=$oldHash }
