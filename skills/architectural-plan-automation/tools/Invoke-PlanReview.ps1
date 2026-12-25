param(
    [Parameter(Mandatory)][string]$Source,
    [Parameter(Mandatory)][string]$Drawing,
    [Parameter(Mandatory)][string]$Basis,
    [Parameter(Mandatory)][string]$WorkDirectory,
    [string]$WorkspaceRoot,
    [string]$BasisDirectory,
    [string[]]$Layouts,
    [switch]$Repair,
    [switch]$Final,
    [switch]$AcPlotCheck,
    [string]$PublishDirectory,
    [string]$PendingAuthorization,
    [ValidatePattern('^[a-fA-F0-9]{32}$')][string]$AuditId = ([guid]::NewGuid().ToString('N'))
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
$admission=Join-Path $skill 'native/plan_release_admission.py'
if ($PublishDirectory -and (!$Final -or $Repair -or $AcPlotCheck)) { throw '发布已有候选须使用只读 -Final，禁止在该步改写候选或只做专项快检。' }
if ($PublishDirectory -and (Test-Path -LiteralPath $PublishDirectory)) { throw '正式发布必须指定全新的交付批次目录。' }
& $py -B -X utf8 $admission protect-candidate $WorkDirectory
if ($LASTEXITCODE -ne 0) { throw '工作目录不得指向正式交付目录。' }
$dir=New-Item -ItemType Directory -Force -Path $WorkDirectory
$lock=Join-Path $dir.FullName ('release-'+[guid]::NewGuid().ToString('N')+'.json')
$identity=Join-Path $skill 'native/plan_runtime_identity.py'
& $py -B -X utf8 $identity begin --root $skill --source $Source --lock $lock --mode audit --machine $machine --actual-input reviewBasis $Basis --actual-input drawing $Drawing
if ($LASTEXITCODE -ne 0) { throw '复核作业版本预检失败' }
$old=$env:PLAN_DRAW_RELEASE_LOCK
$oldHash=$env:PLAN_DRAW_RELEASE_SHA
try {
    $env:PLAN_DRAW_RELEASE_LOCK=$lock
    $env:PLAN_DRAW_RELEASE_SHA=(Get-PlanFileSha256 $lock)
    $audit=Join-Path $dir.FullName ('audit-'+$AuditId)
    $argsList=@('-B','-X','utf8',(Join-Path $skill 'native/plan_job_review.py'),$Source,$Drawing,$Basis,$audit,$WorkspaceRoot)
    if ($PendingAuthorization) { $argsList+=@('--pending-authorization',$PendingAuthorization) }
    if ($BasisDirectory) { $argsList+=@('--basis-directory',$BasisDirectory) }
    if ($Repair) { $argsList+='--repair' }
    if ($Final) { $argsList+='--final' }
    if ($AcPlotCheck) { $argsList+='--ac-plot-check' }
    foreach ($layout in $Layouts) { $argsList+=@('--layout',$layout) }
    & $py @argsList
    $rc=$LASTEXITCODE
    & $py -B -X utf8 $identity verify --root $skill --lock $lock
    if ($LASTEXITCODE -ne 0) { throw '最终复核版本不匹配' }
    if ($rc -ne 0) { throw "独立复核报告有未通过项 $WorkDirectory" }
    if ($Final) {
        $sealArgs=@('-B','-X','utf8',$admission,'seal',$audit,$Source,$Drawing,$Basis)
        if ($Repair) { $sealArgs+='--allow-review-repair' }
        & $py @sealArgs
        if ($LASTEXITCODE -ne 0) { throw '本次完整终核封存失败。' }
    }
    if ($PublishDirectory) {
        $result=& $py -B -X utf8 $admission publish $audit $Drawing $PublishDirectory --source $Source --basis $Basis
        if ($LASTEXITCODE -ne 0) { throw "发布已拒绝：$result" }
        $result | Set-Content -LiteralPath (Join-Path $audit 'publication.json') -Encoding utf8
        Write-Output $result
    }
} finally { $env:PLAN_DRAW_RELEASE_LOCK=$old; $env:PLAN_DRAW_RELEASE_SHA=$oldHash }
