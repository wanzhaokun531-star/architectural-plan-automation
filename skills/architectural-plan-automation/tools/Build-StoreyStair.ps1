param(
    [Parameter(Mandatory)][string]$AutoCADDirectory,
    [Parameter(Mandatory)][string]$Output
)
$ErrorActionPreference = 'Stop'
$native = (Resolve-Path (Join-Path $PSScriptRoot '../native')).Path
$target = [IO.Path]::GetFullPath($Output)
if ((Test-Path -LiteralPath $target) -or [IO.Path]::GetExtension($target) -ne '.dll') {
    throw '请选择新的 DLL 文件名'
}
$compiler = Join-Path $env:WINDIR 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
$references = foreach ($file in 'acmgd.dll','acdbmgd.dll','accoremgd.dll') {
    '/reference:' + (Resolve-Path -LiteralPath (Join-Path $AutoCADDirectory $file)).Path
}
$python = (Get-Command python -CommandType Application | Select-Object -First 1).Source
$pythonResource = [IO.Path]::GetTempFileName()
$presentationCore = Join-Path (Split-Path $compiler) 'WPF/PresentationCore.dll'
try {
    [IO.File]::WriteAllText($pythonResource, $python)
    $solver = Join-Path $native 'stair_design.py'
    & $compiler /nologo /target:library /platform:x64 /codepage:65001 "/out:$target" /reference:System.Web.Extensions.dll /reference:System.Windows.Forms.dll "/reference:$presentationCore" "/resource:$solver,PlanStairSolver" "/resource:$pythonResource,PlanStairPython" @references (Join-Path $native 'StoreyStairCommand.cs') (Join-Path $native 'T20DoubleFlight.cs')
    if ($LASTEXITCODE -ne 0) { throw '天正楼梯命令编译失败' }
} finally {
    Remove-Item -LiteralPath $pythonResource
}
function Get-PlanFileSha256([string]$Path) {
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        $fs = [System.IO.File]::OpenRead($Path)
        try { return ([System.BitConverter]::ToString($sha.ComputeHash($fs)) -replace '-', '').ToUpperInvariant() }
        finally { $fs.Dispose() }
    } finally { $sha.Dispose() }
}
Get-PlanFileSha256 $target
