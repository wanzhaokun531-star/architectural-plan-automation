param(
    [Parameter(Mandatory)][string]$SkillRoot,
    [string]$AutoCADDirectory = 'D:\CAD2020\AutoCAD 2020',
    [string]$OutputDll
)
$ErrorActionPreference = 'Stop'

$SkillRoot = (Resolve-Path -LiteralPath $SkillRoot).Path
if (-not $OutputDll) {
    $OutputDll = Join-Path $SkillRoot 'tools\SourcePlan.dll'
}

$cscCandidates = @(
    'C:\Program Files (x86)\Microsoft Visual Studio\2019\Community\MSBuild\Current\Bin\Roslyn\csc.exe',
    'C:\Program Files (x86)\Microsoft Visual Studio\2019\Professional\MSBuild\Current\Bin\Roslyn\csc.exe',
    'C:\Program Files (x86)\Microsoft Visual Studio\2019\Enterprise\MSBuild\Current\Bin\Roslyn\csc.exe',
    'C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe'
)
$csc = $cscCandidates | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
if (-not $csc) { throw 'csc.exe not found' }

$csFiles = @(Get-ChildItem -LiteralPath (Join-Path $SkillRoot 'native\source_plan') -Filter '*.cs' | Sort-Object Name | ForEach-Object { $_.FullName })
$csFiles += (Join-Path $SkillRoot 'native\PlanTextProperties.cs')

New-Item -ItemType Directory -Force -Path (Split-Path -Parent $OutputDll) | Out-Null
& $csc /nologo /target:library /platform:x64 /codepage:65001 /optimize+ "/out:$OutputDll" `
    "/r:$AutoCADDirectory\acdbmgd.dll" `
    "/r:$AutoCADDirectory\accoremgd.dll" `
    "/r:$AutoCADDirectory\acmgd.dll" `
    /r:System.dll /r:System.Core.dll /r:System.Windows.Forms.dll /r:System.Web.Extensions.dll `
    @csFiles

if ($LASTEXITCODE -ne 0) {
    throw "csc.exe failed with exit code $LASTEXITCODE"
}
$shaAlg = [System.Security.Cryptography.SHA256]::Create()
try {
    $fs = [System.IO.File]::OpenRead($OutputDll)
    try { $sha = ([System.BitConverter]::ToString($shaAlg.ComputeHash($fs))).Replace('-', '') }
    finally { $fs.Dispose() }
} finally { $shaAlg.Dispose() }
Write-Host "Built $OutputDll (SHA256=$sha)" -ForegroundColor Green
