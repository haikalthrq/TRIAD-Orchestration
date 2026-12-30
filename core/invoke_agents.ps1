<#
.SYNOPSIS
  Thin Windows PowerShell shim around core/orchestrator.py (TRIAD-Orchestration).

.EXAMPLE
  . .\core\invoke_agents.ps1
  Initialize-TriadProfile -Repo C:\path\to\any-project
  Invoke-TriadBuilder  -PromptFile .\brief.md -OutDir .\qa -Profile auto -DryRun
  Invoke-TriadReviewer -PromptFile .\p1.md -OutDir .\qa -Pass visual -Images .\view1.jpg -DryRun
#>
Set-StrictMode -Version Latest

$script:TriadRoot = Split-Path -Parent $PSScriptRoot
$script:OrchestratorPy = Join-Path $PSScriptRoot 'orchestrator.py'

function Initialize-TriadProfile {
    [CmdletBinding()]
    param(
        [string]$Repo = '.',
        [string]$Out = '',
        [switch]$Force,
        [switch]$Stdout
    )
    $pyArgs = @($script:OrchestratorPy, 'init', '--repo', $Repo)
    if ($Out)    { $pyArgs += @('--out', $Out) }
    if ($Force)  { $pyArgs += '--force' }
    if ($Stdout) { $pyArgs += '--stdout' }
    & python @pyArgs
}

function Invoke-TriadBuilder {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string]$PromptFile,
        [Parameter(Mandatory)][string]$OutDir,
        [string]$Workdir = '.',
        [string]$Profile = '',
        [ValidateSet('','claude','codex','agy','omp')][string]$Engine = '',
        [string]$Mode = '',
        [string]$Model = '',
        [ValidateSet('auto','micro','standard','heavy')][string]$Tier = 'auto',
        [ValidateSet('','low','medium','high','xhigh','max')][string]$Effort = '',
        [ValidateSet('','low','medium','high','xhigh')][string]$EscalatedFrom = '',
        [ValidateSet('','autonomous','directed')][string]$GuidanceMode = '',
        [string]$McpConfig = '',
        [string]$SettingSources = '',
        [switch]$DisableUserHooks,
        [string]$RunName = 'builder',
        [string]$CycleId = '',
        [string]$TaskId = '',
        [string]$ProjectType = '',
        [string]$TaskType = '',
        [ValidateSet('','low','medium','high','xhigh','max')][string]$Complexity = '',
        [string]$Harness = '',
        [ValidateSet('','unknown','subscription','api','mixed')][string]$BillingMode = '',
        [string]$Ledger = '',
        [switch]$NoEphemeral,
        [switch]$DryRun
    )
    $pyArgs = @($script:OrchestratorPy, 'builder', '--prompt', $PromptFile, '--out-dir', $OutDir, '--workdir', $Workdir, '--tier', $Tier, '--run-name', $RunName)
    if ($Profile)          { $pyArgs += @('--profile', $Profile) }
    if ($Engine)           { $pyArgs += @('--engine', $Engine) }
    if ($Mode)             { $pyArgs += @('--mode', $Mode) }
    if ($Model)            { $pyArgs += @('--model', $Model) }
    if ($Effort)           { $pyArgs += @('--effort', $Effort) }
    if ($EscalatedFrom)    { $pyArgs += @('--escalated-from', $EscalatedFrom) }
    if ($GuidanceMode)     { $pyArgs += @('--guidance-mode', $GuidanceMode) }
    if ($McpConfig)        { $pyArgs += @('--mcp-config', $McpConfig) }
    if ($SettingSources)   { $pyArgs += @('--setting-sources', $SettingSources) }
    if ($DisableUserHooks) { $pyArgs += '--disable-user-hooks' }
    if ($CycleId)          { $pyArgs += @('--cycle-id', $CycleId) }
    if ($TaskId)           { $pyArgs += @('--task-id', $TaskId) }
    if ($ProjectType)      { $pyArgs += @('--project-type', $ProjectType) }
    if ($TaskType)         { $pyArgs += @('--task-type', $TaskType) }
    if ($Complexity)       { $pyArgs += @('--complexity', $Complexity) }
    if ($Harness)          { $pyArgs += @('--harness', $Harness) }
    if ($BillingMode)      { $pyArgs += @('--billing-mode', $BillingMode) }
    if ($Ledger)           { $pyArgs += @('--ledger', $Ledger) }
    if ($NoEphemeral)      { $pyArgs += '--no-ephemeral' }
    if ($DryRun)           { $pyArgs += '--dry-run' }
    & python @pyArgs
}

function Invoke-TriadReviewer {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string]$PromptFile,
        [Parameter(Mandatory)][string]$OutDir,
        [Parameter(Mandatory)][ValidateSet('visual','binary')][string]$Pass,
        [string]$Workdir = '.',
        [string]$Profile = '',
        [ValidateSet('','claude','codex','agy','omp')][string]$Engine = '',
        [string]$Model = '',
        [ValidateSet('auto','micro','standard','heavy')][string]$Tier = 'auto',
        [ValidateSet('','low','medium','high','xhigh','max')][string]$Effort = '',
        [ValidateSet('','low','medium','high','xhigh')][string]$EscalatedFrom = '',
        [string[]]$Images = @(),
        [switch]$UseFallback,
        [string]$RunName = 'reviewer',
        [string]$CycleId = '',
        [string]$TaskId = '',
        [string]$ProjectType = '',
        [string]$TaskType = '',
        [ValidateSet('','low','medium','high','xhigh','max')][string]$Complexity = '',
        [string]$Harness = '',
        [ValidateSet('','unknown','subscription','api','mixed')][string]$BillingMode = '',
        [string]$Ledger = '',
        [switch]$NoEphemeral,
        [switch]$DryRun
    )
    $pyArgs = @($script:OrchestratorPy, 'reviewer', '--prompt', $PromptFile, '--out-dir', $OutDir, '--pass', $Pass, '--workdir', $Workdir, '--tier', $Tier, '--run-name', $RunName)
    if ($Profile)       { $pyArgs += @('--profile', $Profile) }
    if ($Engine)        { $pyArgs += @('--engine', $Engine) }
    if ($Model)         { $pyArgs += @('--model', $Model) }
    if ($Effort)        { $pyArgs += @('--effort', $Effort) }
    if ($EscalatedFrom) { $pyArgs += @('--escalated-from', $EscalatedFrom) }
    if ($Images.Count -gt 0) { $pyArgs += '--images'; $pyArgs += $Images }
    if ($UseFallback)   { $pyArgs += '--use-fallback' }
    if ($CycleId)       { $pyArgs += @('--cycle-id', $CycleId) }
    if ($TaskId)        { $pyArgs += @('--task-id', $TaskId) }
    if ($ProjectType)   { $pyArgs += @('--project-type', $ProjectType) }
    if ($TaskType)      { $pyArgs += @('--task-type', $TaskType) }
    if ($Complexity)    { $pyArgs += @('--complexity', $Complexity) }
    if ($Harness)       { $pyArgs += @('--harness', $Harness) }
    if ($BillingMode)   { $pyArgs += @('--billing-mode', $BillingMode) }
    if ($Ledger)        { $pyArgs += @('--ledger', $Ledger) }
    if ($NoEphemeral)   { $pyArgs += '--no-ephemeral' }
    if ($DryRun)        { $pyArgs += '--dry-run' }
    & python @pyArgs
}

function Invoke-TriadInvestigator {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string]$PromptFile,
        [Parameter(Mandatory)][string]$OutDir,
        [string]$Workdir = '.',
        [string]$Profile = '',
        [ValidateSet('','claude','codex','agy','omp')][string]$Engine = '',
        [string]$Model = '',
        [ValidateSet('auto','micro','standard','heavy')][string]$Tier = 'auto',
        [ValidateSet('','low','medium','high','xhigh','max')][string]$Effort = '',
        [ValidateSet('','low','medium','high','xhigh')][string]$EscalatedFrom = '',
        [ValidateSet('','autonomous','directed')][string]$GuidanceMode = '',
        [switch]$UseFallback,
        [switch]$NoShell,
        [switch]$OmpAllowInvestigatorBash,
        [string]$CodexWslDistro = '',
        [string]$AgyWslDistro = '',
        [switch]$CodexSkipGitRepoCheck,
        [Nullable[int]]$Timeout = $null,
        [Nullable[double]]$TimeoutGrace = $null,
        [string]$StateFile = '',
        [string]$RunId = '',
        [string]$RunName = 'investigator',
        [string]$CycleId = '',
        [string]$TaskId = '',
        [string]$ProjectType = '',
        [string]$TaskType = '',
        [ValidateSet('','low','medium','high','xhigh','max')][string]$Complexity = '',
        [string]$Harness = '',
        [ValidateSet('','unknown','subscription','api','mixed')][string]$BillingMode = '',
        [string]$Ledger = '',
        [switch]$NoEphemeral,
        [switch]$NoLock,
        [switch]$DryRun
    )
    $pyArgs = @($script:OrchestratorPy, 'investigator', '--prompt', $PromptFile, '--out-dir', $OutDir, '--workdir', $Workdir, '--tier', $Tier, '--run-name', $RunName)
    if ($Profile)                  { $pyArgs += @('--profile', $Profile) }
    if ($Engine)                   { $pyArgs += @('--engine', $Engine) }
    if ($Model)                    { $pyArgs += @('--model', $Model) }
    if ($Effort)                   { $pyArgs += @('--effort', $Effort) }
    if ($EscalatedFrom)            { $pyArgs += @('--escalated-from', $EscalatedFrom) }
    if ($GuidanceMode)             { $pyArgs += @('--guidance-mode', $GuidanceMode) }
    if ($UseFallback)              { $pyArgs += '--use-fallback' }
    if ($NoShell)                  { $pyArgs += '--no-shell' }
    if ($OmpAllowInvestigatorBash) { $pyArgs += '--omp-allow-investigator-bash' }
    if ($PSBoundParameters.ContainsKey('CodexWslDistro')) { $pyArgs += "--codex-wsl-distro=$CodexWslDistro" }
    if ($PSBoundParameters.ContainsKey('AgyWslDistro'))   { $pyArgs += "--agy-wsl-distro=$AgyWslDistro" }
    if ($CodexSkipGitRepoCheck)    { $pyArgs += '--codex-skip-git-repo-check' }
    if ($null -ne $Timeout)        { $pyArgs += @('--timeout', "$Timeout") }
    if ($null -ne $TimeoutGrace)   { $pyArgs += @('--timeout-grace', "$TimeoutGrace") }
    if ($StateFile)                { $pyArgs += @('--state-file', $StateFile) }
    if ($RunId)                    { $pyArgs += @('--run-id', $RunId) }
    if ($CycleId)                  { $pyArgs += @('--cycle-id', $CycleId) }
    if ($TaskId)                   { $pyArgs += @('--task-id', $TaskId) }
    if ($ProjectType)              { $pyArgs += @('--project-type', $ProjectType) }
    if ($TaskType)                 { $pyArgs += @('--task-type', $TaskType) }
    if ($Complexity)               { $pyArgs += @('--complexity', $Complexity) }
    if ($Harness)                  { $pyArgs += @('--harness', $Harness) }
    if ($BillingMode)              { $pyArgs += @('--billing-mode', $BillingMode) }
    if ($Ledger)                   { $pyArgs += @('--ledger', $Ledger) }
    if ($NoEphemeral)              { $pyArgs += '--no-ephemeral' }
    if ($NoLock)                   { $pyArgs += '--no-lock' }
    if ($DryRun)                   { $pyArgs += '--dry-run' }
    & python @pyArgs
}

function Invoke-TriadEval {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string[]]$Ledger,
        [ValidateSet('json','markdown')][string]$Format = 'markdown',
        [int]$MinSamples = 5,
        [string]$ProjectType = '',
        [string]$TaskType = '',
        [ValidateSet('','low','medium','high','xhigh','max')][string]$Complexity = '',
        [string]$Harness = '',
        [string]$Out = ''
    )
    $pyArgs = @($script:OrchestratorPy, 'eval', '--format', $Format, '--min-samples', "$MinSamples")
    foreach ($lp in $Ledger) { $pyArgs += @('--ledger', $lp) }
    if ($ProjectType) { $pyArgs += @('--project-type', $ProjectType) }
    if ($TaskType)    { $pyArgs += @('--task-type', $TaskType) }
    if ($Complexity)  { $pyArgs += @('--complexity', $Complexity) }
    if ($Harness)     { $pyArgs += @('--harness', $Harness) }
    if ($Out)         { $pyArgs += @('--out', $Out) }
    & python @pyArgs
}
