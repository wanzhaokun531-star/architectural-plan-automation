param(
    [Parameter(Mandatory)][string]$Drawing,
    [Parameter(Mandatory)][string]$Basis,
    [Parameter(Mandatory)][string]$Output,
    [Parameter(Mandatory)][string]$WorkDirectory,
    [string]$WorkspaceRoot
)
$ErrorActionPreference = 'Stop'
function Get-PlanFileSha256([string]$Path) {
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        $fs = [System.IO.File]::OpenRead($Path)
        try { return ([System.BitConverter]::ToString($sha.ComputeHash($fs)) -replace '-', '').ToUpperInvariant() }
        finally { $fs.Dispose() }
    } finally { $sha.Dispose() }
}
$skill = Split-Path -Parent $PSScriptRoot
if (!$WorkspaceRoot) { $WorkspaceRoot = $skill }
$machine = Join-Path $WorkspaceRoot 'host/machine.json'
$py = (Get-Content -LiteralPath $machine -Raw -Encoding utf8 | ConvertFrom-Json).python
$dir = New-Item -ItemType Directory -Force -Path $WorkDirectory
$lock = Join-Path $dir.FullName ('release-' + [guid]::NewGuid().ToString('N') + '.json')
$identity = Join-Path $skill 'native/plan_runtime_identity.py'
& $py -B -X utf8 $identity begin --root $skill --source $Drawing --lock $lock --mode audit --machine $machine --actual-input reviewBasis $Basis
if ($LASTEXITCODE -ne 0) { throw '空调专项修订作业版本预检失败' }
$old = $env:PLAN_DRAW_RELEASE_LOCK
$oldHash = $env:PLAN_DRAW_RELEASE_SHA
try {
    $env:PLAN_DRAW_RELEASE_LOCK = $lock
    $env:PLAN_DRAW_RELEASE_SHA = (Get-PlanFileSha256 $lock)
    $workRun = Join-Path $dir.FullName ('ac-apply-' + [guid]::NewGuid().ToString('N'))
    & $py -B -X utf8 (Join-Path $skill 'native/indoor_ac.py') apply $Basis --drawing $Drawing --work $workRun --output $Output --workspace $WorkspaceRoot
    $rc = $LASTEXITCODE
    & $py -B -X utf8 $identity verify --root $skill --lock $lock
    if ($LASTEXITCODE -ne 0) { throw '空调专项修订终核版本不匹配' }
    if ($rc -ne 0) { throw "空调专项修订执行失败 $WorkDirectory" }
} finally {
    $env:PLAN_DRAW_RELEASE_LOCK = $old
    $env:PLAN_DRAW_RELEASE_SHA = $oldHash
}
