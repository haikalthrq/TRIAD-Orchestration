<#
.SYNOPSIS
  Thin Windows PowerShell shim around core/orchestrator.py (TRIAD-Orchestration).

.EXAMPLE
  . .\core\invoke_agents.ps1
  Invoke-TriadBuilder  -PromptFile .\brief.md -OutDir .\qa -Profile .\adapters\roblox-studio\profile.json -DryRun
  Invoke-TriadReviewer -PromptFile .\p1.md -OutDir .\qa -Pass visual -Images .\view1.jpg -DryRun
#>
Set-StrictMode -Version Latest

$script:TriadRoot = Split-Path -Parent $PSScriptRoot
$script:OrchestratorPy = Join-Path $PSScriptRoot 'orchestrator.py'

function Invoke-TriadBuilder {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string]$PromptFile,
        [Parameter(Mandatory)][string]$OutDir,
        [string]$Workdir = '.',
        [string]$Profile = '',
        [string]$Model = '',
        [ValidateSet('auto','micro','standard','heavy')][string]$Tier = 'auto',
        [ValidateSet('','low','medium','high')][string]$Effort = '',
        [ValidateSet('','low','medium')][string]$EscalatedFrom = '',
        [double]$MaxBudgetUsd = 0,
        [string]$McpConfig = '',
        [string]$RunName = 'builder',
        [string]$Ledger = '',
        [switch]$DryRun
    )
    $pyArgs = @($script:OrchestratorPy, 'builder', '--prompt', $PromptFile, '--out-dir', $OutDir, '--workdir', $Workdir, '--tier', $Tier, '--run-name', $RunName)
    if ($Profile)       { $pyArgs += @('--profile', $Profile) }
    if ($Model)         { $pyArgs += @('--model', $Model) }
    if ($Effort)        { $pyArgs += @('--effort', $Effort) }
    if ($EscalatedFrom) { $pyArgs += @('--escalated-from', $EscalatedFrom) }
    if ($MaxBudgetUsd -gt 0) { $pyArgs += @('--max-budget-usd', [string]$MaxBudgetUsd) }
    if ($McpConfig)     { $pyArgs += @('--mcp-config', $McpConfig) }
    if ($Ledger)        { $pyArgs += @('--ledger', $Ledger) }
    if ($DryRun)        { $pyArgs += '--dry-run' }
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
        [string]$Model = '',
        [ValidateSet('auto','micro','standard','heavy')][string]$Tier = 'auto',
        [ValidateSet('','low','medium','high')][string]$Effort = '',
        [ValidateSet('','low','medium')][string]$EscalatedFrom = '',
        [string[]]$Images = @(),
        [string]$RunName = 'reviewer',
        [string]$Ledger = '',
        [switch]$DryRun
    )
    $pyArgs = @($script:OrchestratorPy, 'reviewer', '--prompt', $PromptFile, '--out-dir', $OutDir, '--pass', $Pass, '--workdir', $Workdir, '--tier', $Tier, '--run-name', $RunName)
    if ($Profile)       { $pyArgs += @('--profile', $Profile) }
    if ($Model)         { $pyArgs += @('--model', $Model) }
    if ($Effort)        { $pyArgs += @('--effort', $Effort) }
    if ($EscalatedFrom) { $pyArgs += @('--escalated-from', $EscalatedFrom) }
    if ($Images.Count -gt 0) { $pyArgs += '--images'; $pyArgs += $Images }
    if ($Ledger)        { $pyArgs += @('--ledger', $Ledger) }
    if ($DryRun)        { $pyArgs += '--dry-run' }
    & python @pyArgs
}
