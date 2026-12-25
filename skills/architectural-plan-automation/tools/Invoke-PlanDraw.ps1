param(
    [Parameter(Mandatory)][string]$Source,
    [ValidateSet('generate','revise')][string]$Mode='generate',
    [Parameter(Mandatory)][string]$Output,
    [string]$PlanSpec,
    [string]$ReviewBasis,
    [string]$BasisDirectory,
    [string]$WorkspaceRoot,
    [string]$WorkDirectory,
    [string]$ProjectParameters,
    [string]$PlotStyle,
    [string]$AxisAdoption,
    [string]$RequiredRules,
    [switch]$InspectFramedLinework,
    [string]$LineworkUnitBasis,
    [string]$LineworkDoorHeightBasis,
    [string]$AcModel,
    [ValidateSet('publish','candidate')][string]$Stage='publish'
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
if (!$InspectFramedLinework -and !$env:PLAN_DRAW_RELEASE_LOCK) {
    . (Join-Path $PSScriptRoot 'Invoke-PlanRelease.ps1')
    Invoke-PlanRelease -Entry $PSCommandPath -Request $PSBoundParameters
    return
}
$routeFile = Join-Path $PSScriptRoot '../assets/local-generation-routes.json'
if (!$PlanSpec -and $Mode -eq 'generate' -and !$InspectFramedLinework -and
    (Test-Path -LiteralPath $routeFile -PathType Leaf)) {
    $sourceHash = Get-PlanFileSha256 $Source
    $routes = (Get-Content -LiteralPath $routeFile -Raw -Encoding UTF8 | ConvertFrom-Json).projects
    $property = $routes.PSObject.Properties[$sourceHash]
    if ($null -ne $property) {
        $route = $property.Value
        $binding = Get-Content -LiteralPath $env:PLAN_DRAW_RELEASE_LOCK -Raw -Encoding utf8 | ConvertFrom-Json
        $selected = $binding.selected
        $target = Join-Path $selected 'tools/Invoke-PlanDraw.ps1'
        if ((Get-PlanFileSha256 $target) -ne $route.entrySHA256) {
            throw '本机已核验的整图生成入口发生变化，请重新核对登记。'
        }
        $parameters = @{}
        foreach ($key in $PSBoundParameters.Keys) { $parameters[$key] = $PSBoundParameters[$key] }
        if (!$ProjectParameters -and $route.project) { $parameters.ProjectParameters = $route.project }
        if (!$AxisAdoption -and $route.adoption) { $parameters.AxisAdoption = $route.adoption }
        if (!$PlotStyle -and $route.plotStyle) { $parameters.PlotStyle = $route.plotStyle }
        if (!$RequiredRules -and $route.requiredRules) { $parameters.RequiredRules = $route.requiredRules }
        $routeMachine = Join-Path $selected 'host/machine.json'
        $routePy = (Get-Content -LiteralPath $routeMachine -Raw -Encoding utf8 | ConvertFrom-Json).python
        $preflight = Join-Path $PSScriptRoot '../native/runtime_preflight.py'
        $preflightArgs = @('--mode','generate','--source',$Source,'--workspace-root',$selected)
        if ($binding.inputs.reviewBasis) { $preflightArgs += @('--review-basis',$binding.inputs.reviewBasis.path) }
        & $routePy -B -X utf8 $preflight @preflightArgs
        if ($LASTEXITCODE -ne 0) { throw '历史写图所选宿主预检未通过' }
        $identity = Join-Path $PSScriptRoot '../native/plan_runtime_identity.py'
        $historicalArgs = @()
        $parameters.Remove('WorkspaceRoot')
        $parameters.Remove('BasisDirectory')
        foreach ($key in $parameters.Keys) { $historicalArgs += @("-$key",[string]$parameters[$key]) }
        & $routePy -B -X utf8 $identity run-historical $env:PLAN_DRAW_RELEASE_LOCK (Get-Process -Id $PID).Path @historicalArgs
        exit $LASTEXITCODE
    }
}
$machine = Join-Path $PSScriptRoot '../host/machine.json'
if ($WorkspaceRoot) {
    $machine = Join-Path $WorkspaceRoot 'host/machine.json'
}
$python = 'python'
if (Test-Path -LiteralPath $machine -PathType Leaf) {
    $python = (Get-Content -LiteralPath $machine -Raw -Encoding UTF8 | ConvertFrom-Json).python
}
if ($PlanSpec) {
    if ($Mode -ne 'generate' -or $InspectFramedLinework) {
        throw '-PlanSpec 仅支持 -Mode generate 通用整图生成，且不能与 -InspectFramedLinework 混用。'
    }
    $basisPath = $ReviewBasis
    if (!$basisPath) {
        $sourceHash = Get-PlanFileSha256 $Source
        $declaredBasis = Join-Path $PSScriptRoot ("../assets/project-review-bases/$sourceHash.json")
        if (Test-Path -LiteralPath $declaredBasis -PathType Leaf) { $basisPath = $declaredBasis }
    }
    if (!$basisPath) { throw '使用 -PlanSpec 必须提供 -ReviewBasis。' }
    $workDir = if ($WorkDirectory) { $WorkDirectory } else { Join-Path $env:LOCALAPPDATA 'PlanSkill' }
    $drawArgs = @('-B', '-X', 'utf8', (Join-Path $PSScriptRoot '../native/source_bound_draw.py'), '--source', $Source, '--plan', $PlanSpec, '--basis', $basisPath, '--output', $Output, '--work', $workDir)
    if ($RequiredRules) { $drawArgs += @('--required-rules', $RequiredRules) }
    if ($AcModel) { $drawArgs += @('--ac-model', $AcModel) }
    if ($BasisDirectory) { $drawArgs += @('--basis-directory', $BasisDirectory) }
    & $python @drawArgs
    exit $LASTEXITCODE
}
if ($InspectFramedLinework) {
    if ($RequiredRules) {
        throw 'Read-only linework inventory cannot run writer rules.'
    }
    $intake = Join-Path $PSScriptRoot '../native/framed_linework.py'
    $work = if ($WorkDirectory) { $WorkDirectory } else { Join-Path $env:TEMP ('plan-linework-' + [guid]::NewGuid().ToString('N')) }
    $argsList = @('-B','-X','utf8',$intake,'--source',$Source,'--out',$Output,'--work',$work,'--machine',$machine)
    if ($LineworkUnitBasis) { $argsList += @('--unit-basis',$LineworkUnitBasis) }
    if ($LineworkDoorHeightBasis) { $argsList += @('--door-height-basis',$LineworkDoorHeightBasis) }
    & $python @argsList
    exit $LASTEXITCODE
}
throw '未命中已登记分流项目。新原图整图深化请先运行 tools/Invoke-PlanIntake.ps1 体检，并传入 -PlanSpec <plan.json> -ReviewBasis <basis.json>。'
