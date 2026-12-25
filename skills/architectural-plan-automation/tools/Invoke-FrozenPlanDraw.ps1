$ErrorActionPreference = 'Stop'
$sha = [Security.Cryptography.SHA256]::Create()
try {
    $lockBytes = [IO.File]::ReadAllBytes($env:PLAN_DRAW_RELEASE_LOCK)
    if (([BitConverter]::ToString($sha.ComputeHash($lockBytes)) -replace '-', '') -ne $env:PLAN_DRAW_RELEASE_SHA) {
        throw '历史子作业的版本锁已变化'
    }
    $job = [Text.Encoding]::UTF8.GetString($lockBytes) | ConvertFrom-Json
    $file = Join-Path $job.selected 'tools/Invoke-PlanDraw.ps1'
    $bytes = [IO.File]::ReadAllBytes($file)
    $actual = ([BitConverter]::ToString($sha.ComputeHash($bytes)) -replace '-', '')
} finally { $sha.Dispose() }
if ($actual -ne $job.files.'tools/Invoke-PlanDraw.ps1') { throw "历史入口字节与作业锁不符 $file" }

# Windows PowerShell 5 reads UTF-8 scripts without a BOM in the system ANSI code page.
# Preserve the original script path so $PSScriptRoot still selects the frozen writer.
$text = ([Text.UTF8Encoding]::new($false, $true)).GetString($bytes).TrimStart([char]0xFEFF)
$tokens = $null
$errors = $null
$ast = [Management.Automation.Language.Parser]::ParseInput($text, $file, [ref]$tokens, [ref]$errors)
if ($errors.Count) { throw $errors[0] }
$parameters = @{}
foreach ($option in $job.launcherArguments.PSObject.Properties) { $parameters[$option.Name] = $option.Value }
& ($ast.GetScriptBlock()) @parameters
exit $LASTEXITCODE
