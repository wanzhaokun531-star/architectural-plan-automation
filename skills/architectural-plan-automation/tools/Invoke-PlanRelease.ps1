function Get-PlanFileSha256([string]$Path) {
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        $fs = [System.IO.File]::OpenRead($Path)
        try { return ([System.BitConverter]::ToString($sha.ComputeHash($fs)) -replace '-', '').ToUpperInvariant() }
        finally { $fs.Dispose() }
    } finally { $sha.Dispose() }
}
function Invoke-PlanRelease {
    param([string]$Entry, [hashtable]$Request)
    $root = Split-Path (Split-Path $Entry -Parent) -Parent
    $machine = Join-Path $root 'host/machine.json'
    if ($Request.WorkspaceRoot) { $machine = Join-Path $Request.WorkspaceRoot 'host/machine.json' }
    $py = (Get-Content -LiteralPath $machine -Raw -Encoding utf8 | ConvertFrom-Json).python
    $script = Join-Path $root 'native/plan_runtime_identity.py'
    $folder = if ($Request.WorkDirectory) { $Request.WorkDirectory } else { Join-Path $env:LOCALAPPDATA 'PlanSkill' }
    $records = New-Item -ItemType Directory -Force -Path (Join-Path $folder 'release-runs')
    $job = New-Item -ItemType Directory -Path (Join-Path $records.FullName ([guid]::NewGuid().ToString('N')))
    $lock = Join-Path $job.FullName 'release.json'
    $arguments = @('-B','-X','utf8',$script,'begin','--root',$root,'--source',$Request.Source,'--lock',$lock)
    if ($Request.Mode) { $arguments += @('--mode',$Request.Mode) }
    if ($Request.WorkspaceRoot) { $arguments += @('--machine',$machine) }
    if ($Request.Module) { $arguments += @('--module',$Request.Module) }
    if ($Request.Module -or $Request.TemplateSheets -or $Request.PlanSpec) { $arguments += '--direct' }
    $inputs = @{ProjectParameters='project'; AxisAdoption='adoption'; TemplateSheets='sheets'; AxisRegistry='axisRegistry'; AxisScope='axisScope';
                PlanSpec='planSpec'; ReviewBasis='reviewBasis'; SourceGeometryProof='sourceGeometry'; SourceOperations='sourceOperations'; QualityBasis='qualityBasis';
                QualityClosureReport='qualityClosure'; SubmissionClock='submissionClock'}
    foreach ($key in $inputs.Keys) {
        if ($Request[$key]) { $arguments += @('--actual-input',$inputs[$key],$Request[$key]) }
    }
    & $py @arguments
    if ($LASTEXITCODE -ne 0) { throw "平面作业版本核对失败 $lock" }
    $saved = $env:PLAN_DRAW_RELEASE_LOCK
    $savedHash = $env:PLAN_DRAW_RELEASE_SHA
    $basis = $Request.ReviewBasis
    $declared = Join-Path $root ('assets/project-review-bases/' + (Get-PlanFileSha256 $Request.Source) + '.json')
    if (!$basis -and (Test-Path -LiteralPath $declared)) { $basis = $declared }
    $inner = @{}; foreach ($key in $Request.Keys) { $inner[$key]=$Request[$key] }
    $inner.Remove('ReviewBasis')
    if ($Request.PlanSpec -and !$basis) {
        throw '使用通用 -PlanSpec 入口必须同时提供冻结复核依据 -ReviewBasis（或提前登记同源 basis）。'
    }
    if (!$basis) {
        if (!$inner.WorkDirectory) { $inner.WorkDirectory = Join-Path $job.FullName 'generation' }
        [ordered]@{
            source=(Get-PlanFileSha256 $Request.Source)
            reviewBasisApplied=$false
            independentDrawingReviewSkipped=$true
            hostModulesVerified=$false
            workDirectory=$inner.WorkDirectory
            warning='未提供原图逐项复核依据（-ReviewBasis），跳过独立重开画图复核；若执行了自有 CAD 写图仍核验模块指纹。'
            reason='本次按既有入口运行，未提供原图逐项复核依据。'
        } | ConvertTo-Json | Set-Content -Encoding UTF8 (Join-Path $job.FullName 'scope-status.json')
        Write-Warning "未提供 -ReviewBasis，跳过独立成图逐项复核；范围记录见 $($job.FullName)/scope-status.json"
    }
    if ($basis) {
        $dest = [IO.Path]::GetFullPath($Request.Output)
        $stageRoot = Join-Path $job.FullName 'publication'
        $stage = New-Item -ItemType Directory -Path $stageRoot
        $inner.Output = Join-Path $stage.FullName ([IO.Path]::GetFileName($dest))
        if (!$inner.WorkDirectory) { $inner.WorkDirectory = Join-Path $job.FullName 'generation' }
        $frozenBasis = Join-Path $job.FullName 'review-basis.json'
        Copy-Item -LiteralPath $basis -Destination $frozenBasis
        if ($Request.PlanSpec) {
            $inner.ReviewBasis = $frozenBasis
            $inner.BasisDirectory = Split-Path -Parent (Resolve-Path -LiteralPath $basis).Path
        }
    }
    try {
        $env:PLAN_DRAW_RELEASE_LOCK = $lock
        $env:PLAN_DRAW_RELEASE_SHA = (Get-PlanFileSha256 $lock)
        & $Entry @inner
        $rc = $LASTEXITCODE
        if ($rc -eq 0 -and !$basis -and (Test-Path -LiteralPath $inner.WorkDirectory -PathType Container)) {
            $hostReceipts = @(Get-ChildItem -LiteralPath $inner.WorkDirectory -Filter 'receipt.json' -Recurse -File -ErrorAction SilentlyContinue) + @(Get-ChildItem -LiteralPath $inner.WorkDirectory -Filter 'host.json' -Recurse -File -ErrorAction SilentlyContinue)
            if ($hostReceipts.Count -gt 0) {
                & $py -B -X utf8 $script hosts --root $inner.WorkDirectory --lock $lock
                if ($LASTEXITCODE -ne 0) { throw "实际 CAD 写图模块核验失败 $job" }
                [ordered]@{
                    source=(Get-PlanFileSha256 $Request.Source)
                    reviewBasisApplied=$false
                    independentDrawingReviewSkipped=$true
                    hostModulesVerified=$true
                    workDirectory=$inner.WorkDirectory
                    warning='已核实际 CAD 写图模块指纹，但因未提供 -ReviewBasis 未执行独立成图逐项复核。'
                    reason='本次按既有入口运行，未提供原图逐项复核依据。'
                } | ConvertTo-Json | Set-Content -Encoding UTF8 (Join-Path $job.FullName 'scope-status.json')
            }
        }
        if ($rc -eq 0 -and $basis) {
            & $py -B -X utf8 $script hosts --root $inner.WorkDirectory --lock $lock
            if ($LASTEXITCODE -ne 0) { throw "实际 CAD 写图模块核验失败 $job" }
            $native = Join-Path $root 'native/plan_job_review.py'
            $check = Join-Path $job.FullName 'drawing-review'
            $hostRoot = if ($Request.WorkspaceRoot) { $Request.WorkspaceRoot } else { $root }
            $candidates = @(Get-ChildItem -LiteralPath $stage.FullName -Filter '*.dwg' -File)
            if ($candidates.Count -ne 1) { throw "作业未产生唯一候选 DWG $stage" }
            [ordered]@{
                lockSHA256 = (Get-PlanFileSha256 $lock)
                drawingSHA256 = (Get-PlanFileSha256 $candidates[0].FullName)
                basisSHA256 = (Get-PlanFileSha256 $frozenBasis)
                loadsSHA256 = (Get-PlanFileSha256 (Join-Path $job.FullName 'native-loads.json'))
            } | ConvertTo-Json | Set-Content -Encoding UTF8 (Join-Path $job.FullName 'staged-candidate.json')
            & $py -B -X utf8 $native $Request.Source $candidates[0].FullName $frozenBasis $check $hostRoot --repair --final --basis-directory (Split-Path -Parent (Resolve-Path -LiteralPath $basis).Path)
            if ($LASTEXITCODE -ne 0) { throw "候选图未通过独立重开：$check" }
        }
        & $py -B -X utf8 $script verify --root $root --lock $lock
        if ($LASTEXITCODE -ne 0) { throw "终核时版本发生变化 $lock" }
        if ($rc -ne 0) { throw "出图入口返回 $rc，作业记录 $lock" }
        if ($basis) {
            & $py -B -X utf8 $script publish --root $stage.FullName --lock $lock --output $dest
            if ($LASTEXITCODE -ne 0) { throw "同版成果发布失败 $job" }
        }
    }
    finally { $env:PLAN_DRAW_RELEASE_LOCK = $saved; $env:PLAN_DRAW_RELEASE_SHA = $savedHash }
}
