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
    if ($Ledger)        { $pyArgs += @('--ledger', $Ledger) }
    if ($NoEphemeral)   { $pyArgs += '--no-ephemeral' }
    if ($DryRun)        { $pyArgs += '--dry-run' }
    & python @pyArgs
}
