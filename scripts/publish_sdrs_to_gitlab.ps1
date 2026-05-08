param(
    [string]$ProjectPath = "C:\Users\mscaff\Downloads\SDRS",
    [string]$RemoteUrl = "https://gitlab.10.1.7.47.sslip.io/teste-importar/testesdrs.git",
    [string]$TargetBranch = "import-sdrs",
    [string]$CommitMessage = "Atualiza projeto SDRS",
    [switch]$PushMain
)

$ErrorActionPreference = "Stop"

function Run-Git {
    param([Parameter(Position = 0, ValueFromRemainingArguments = $true)][string[]]$GitArgs)
    & git -C $ProjectPath @GitArgs
    if ($LASTEXITCODE -ne 0) {
        throw "git $($GitArgs -join ' ') failed with exit code $LASTEXITCODE"
    }
}

if (-not (Test-Path -LiteralPath $ProjectPath)) {
    throw "Project path not found: $ProjectPath"
}

if (-not (Test-Path -LiteralPath (Join-Path $ProjectPath ".git"))) {
    & git -C $ProjectPath init
    if ($LASTEXITCODE -ne 0) {
        throw "git init failed with exit code $LASTEXITCODE"
    }
}

$origin = & git -C $ProjectPath remote get-url origin 2>$null
if ($LASTEXITCODE -ne 0) {
    Run-Git remote add origin $RemoteUrl
} elseif ($origin -ne $RemoteUrl) {
    Run-Git remote set-url origin $RemoteUrl
}

Run-Git add -A

$status = & git -C $ProjectPath status --porcelain
if ($status) {
    Run-Git commit -m $CommitMessage
} else {
    Write-Host "No local changes to commit."
}

$currentBranch = (& git -C $ProjectPath branch --show-current).Trim()
if (-not $currentBranch) {
    $currentBranch = "HEAD"
}

Run-Git fetch origin

if ($PushMain) {
    Run-Git push origin "${currentBranch}:main"
    Write-Host "Published to main."
    exit 0
}

Run-Git push origin "${currentBranch}:$TargetBranch"

$projectUrl = $RemoteUrl -replace "\.git$", ""
$encodedBranch = [uri]::EscapeDataString($TargetBranch)
Write-Host "Published to branch: $TargetBranch"
Write-Host "Merge request:"
Write-Host "$projectUrl/-/merge_requests/new?merge_request%5Bsource_branch%5D=$encodedBranch"
