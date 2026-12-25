# Windows PowerShell / PowerShell 7. Setup never starts a paid run.
param(
    [ValidateSet("Setup", "Smoke", "Compare", "Manual")][string]$Mode = "Setup",
    [ValidateSet("Original", "Core", "Qwen", "QwenControl")][string]$Panel = "Original",
    [ValidateSet("Base", "Holdout", "Combined", "Continuity", "Dialogue", "Blind", "Trial20")][string]$Suite = "Base"
)
$ErrorActionPreference = "Stop"
if ($Mode -eq "Manual" -and ($Panel -ne "Core" -or $Suite -ne "Base")) {
    throw "Manual input requires -Panel Core and no scripted suite."
}
if ($env:OS -ne "Windows_NT") { throw "Windows DPAPI is required." }
$root = Split-Path -Parent $PSScriptRoot
$store = Join-Path $root "private\pilot.dpapi.json"
$providers = "OPENAI", "GEMINI", "ANTHROPIC"
$selection = "all"
if ($Panel -eq "Core") {
    $store = Join-Path $root "private\pilot-core.dpapi.json"
    $providers = "OPENAI", "ANTHROPIC"
    $selection = "core"
} elseif ($Panel -in "Qwen", "QwenControl") {
    $store = Join-Path $root "private\pilot-qwen.dpapi.json"
    $providers = "OPENAI", "ANTHROPIC", "QWEN", "QWEN_WORKSPACE"
    $selection = if ($Panel -eq "Qwen") { "qwen-suite" } else { "qwen-control" }
}
if ($Mode -eq "Setup") {
    $encrypted = @{}
    foreach ($name in $providers) {
        $prompt = if ($name -eq "QWEN_WORKSPACE") { "Alibaba Cloud Singapore Workspace ID" }
                  else { "$name API key" }
        $secret = Read-Host -Prompt $prompt -AsSecureString
        try {
            $min = if ($name -eq "QWEN_WORKSPACE") { 1 } else { 10 }
            if ($secret.Length -lt $min) { throw "Empty or invalid value for $name" }
            $encrypted[$name] = ConvertFrom-SecureString -SecureString $secret
        } finally {
            $secret.Dispose()
        }
    }
    [void][System.IO.Directory]::CreateDirectory((Split-Path -Parent $store))
    [System.IO.File]::WriteAllText($store, ($encrypted | ConvertTo-Json))
    Write-Output "Encrypted for this Windows account. No model requests sent."
    return
}
$encrypted = Get-Content -LiteralPath $store -Raw | ConvertFrom-Json
$previous = @{}
try {
    foreach ($name in $providers) {
        $var = "AXON_PILOT_$name"
        $previous[$var] = [Environment]::GetEnvironmentVariable($var, "Process")
        $secret = ConvertTo-SecureString -String $encrypted.$name
        try {
            $credential = [System.Management.Automation.PSCredential]::new($name, $secret)
            [Environment]::SetEnvironmentVariable($var, $credential.GetNetworkCredential().Password, "Process")
        } finally {
            $secret.Dispose()
        }
    }
    if ($Mode -eq "Manual") {
        & (Join-Path $root ".venv\Scripts\python.exe") -X utf8 -B (Join-Path $root "tests\manual54.py") --live
        if ($LASTEXITCODE -ne 0) { throw "Manual lab interrupted." }
        return
    }
    # The first continuity dialogue has six turns and needs ten calls even without retries.
    $smokeCalls = if ($Suite -in "Continuity", "Dialogue") { "18" } else { "9" }
    $options = if ($Mode -eq "Smoke") { "--smoke", "--max-calls", $smokeCalls, "--budget", "0.05" }
               else { "--max-calls", "126", "--budget", "0.25" }
    if ($Suite -in "Blind", "Trial20") {
        if ($Panel -ne "Core") { throw "This suite requires -Panel Core" }
        $casesLimit = if ($Suite -eq "Trial20") { "204" } else { "123" }
        if ($Mode -eq "Compare") { $options = "--max-calls", $casesLimit, "--budget", "0.10" }
        else { $options = "--smoke", "--max-calls", "18", "--budget", "0.02" }
    }
    & (Join-Path $root ".venv\Scripts\python.exe") -B (Join-Path $root "tools\model_pilot.py") --live --provider $selection --suite $Suite.ToLowerInvariant() @options
    if ($LASTEXITCODE -ne 0) { throw "Pilot incomplete or dialogue checks failed. Review the report." }
} finally {
    foreach ($var in $previous.Keys) {
        [Environment]::SetEnvironmentVariable($var, $previous[$var], "Process")
    }
}

