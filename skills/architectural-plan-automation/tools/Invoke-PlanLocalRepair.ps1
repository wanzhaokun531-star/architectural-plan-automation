param(
    [Parameter(Mandatory)][string]$Source,
    [Parameter(Mandatory)][string]$Drawing,
    [Parameter(Mandatory)][string]$RepairSpec,
    [Parameter(Mandatory)][string]$Output,
    [Parameter(Mandatory)][string]$WorkDirectory,
    [string]$Basis,
    [string[]]$Layouts,
    [switch]$PlotCheck,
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
& $py -B -X utf8 (Join-Path $skill 'native/plan_release_admission.py') protect-candidate $Output $WorkDirectory
if ($LASTEXITCODE -ne 0) { throw '候选修正输出与工作目录不得指向正式交付目录。' }
$dir = New-Item -ItemType Directory -Force -Path $WorkDirectory
$lock = Join-Path $dir.FullName ('release-' + [guid]::NewGuid().ToString('N') + '.json')
$identity = Join-Path $skill 'native/plan_runtime_identity.py'
$beginArgs = @('-B', '-X', 'utf8', $identity, 'begin', '--root', $skill, '--source', $Source, '--lock', $lock, '--mode', 'audit', '--machine', $machine, '--actual-input', 'repairSpec', $RepairSpec, '--actual-input', 'drawing', $Drawing)
if ($Basis) { $beginArgs += @('--actual-input', 'reviewBasis', $Basis) }
& $py @beginArgs
if ($LASTEXITCODE -ne 0) { throw '局部修正作业版本预检失败' }
$old = $env:PLAN_DRAW_RELEASE_LOCK
$oldHash = $env:PLAN_DRAW_RELEASE_SHA
try {
    $env:PLAN_DRAW_RELEASE_LOCK = $lock
    $env:PLAN_DRAW_RELEASE_SHA = (Get-PlanFileSha256 $lock)
    $argsList = @(
        '-B', '-X', 'utf8', (Join-Path $skill 'native/plan_local_repair.py'),
        '--source', $Source,
        '--drawing', $Drawing,
        '--repair-spec', $RepairSpec,
        '--output', $Output,
        '--work', $dir.FullName,
        '--workspace', $WorkspaceRoot
    )
    if ($Basis) { $argsList += @('--basis', $Basis) }
    $expandedLayouts = @($Layouts | ForEach-Object { $_ -split ',' } | ForEach-Object { $_.Trim() } | Where-Object { $_ })
    foreach ($layout in $expandedLayouts) { $argsList += @('--layout', $layout) }
    if ($PlotCheck) { $argsList += '--plot-check' }
    & $py @argsList
    $rc = $LASTEXITCODE
    & $py -B -X utf8 $identity verify --root $skill --lock $lock
    if ($LASTEXITCODE -ne 0) { throw '局部修正终核版本不匹配' }
    if ($rc -ne 0) { throw "局部修正执行失败 $WorkDirectory" }
} finally {
    $env:PLAN_DRAW_RELEASE_LOCK = $old
    $env:PLAN_DRAW_RELEASE_SHA = $oldHash
}
